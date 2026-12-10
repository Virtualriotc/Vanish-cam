"""Dedicated real-time audio subprocess for VanishCam Voice Studio.

Isolates CoreAudio / PortAudio callbacks from 30 fps OpenCV & Apple Vision video
processing in the main camera worker, eliminating Python GIL stalls and CoreAudio
`HALS_OverloadMessage` dropouts during live Microsoft Teams / Zoom calls.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from vanish_cam.voice import (
    BUILTIN_AI_VOICES,
    VALID_STUDIO_PRESETS,
    CustomVoiceStore,
    VoiceEngine,
    _builtin_ai_voice_path,
    _check_onnx_available,
)

LOG = logging.getLogger("vanish_cam.voice_worker")
_PREFIX = "@@VOICE@@ "


def _emit(payload: dict[str, Any]) -> None:
    try:
        sys.stdout.write(_PREFIX + json.dumps(payload, separators=(",", ":")) + "\n")
        sys.stdout.flush()
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VanishCam isolated audio worker")
    parser.add_argument("--voices-dir", type=str, required=True)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s [voice] %(message)s", stream=sys.stderr)
    stop_evt = threading.Event()
    status_dirty = threading.Event()

    def _on_status() -> None:
        status_dirty.set()

    def _on_notice(level: str, message: str) -> None:
        _emit({"type": "notice", "level": level, "message": message})

    def _on_cfg() -> None:
        _emit({"type": "config_change"})

    eng = VoiceEngine(
        voices_dir=Path(args.voices_dir),
        on_status_change=_on_status,
        on_notice=_on_notice,
        on_config_change=_on_cfg,
    )

    def _status_pump() -> None:
        last_sent = 0.0
        while not stop_evt.is_set():
            triggered = status_dirty.wait(timeout=0.12)
            status_dirty.clear()
            now = time.monotonic()
            active = eng.enabled or eng.monitor_enabled or eng.starting or eng.testing or eng.recording_sample
            if triggered or (active and (now - last_sent) >= 0.12):
                _emit({"type": "status", "data": eng.status_dict()})
                last_sent = now

    pump_thr = threading.Thread(target=_status_pump, name="voice-status-pump", daemon=True)
    pump_thr.start()
    _emit({"type": "status", "data": eng.status_dict()})

    try:
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                cmd_obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(cmd_obj, dict):
                continue
            cmd = cmd_obj.get("cmd")
            if cmd == "quit":
                break
            elif cmd == "start":
                eng.start_async()
            elif cmd == "stop":
                eng.stop()
            elif cmd == "set_monitor":
                eng.set_monitor(bool(cmd_obj.get("enabled")))
            elif cmd == "set_preset":
                p = cmd_obj.get("preset")
                if isinstance(p, str):
                    eng.set_preset(p, silent=bool(cmd_obj.get("silent", False)))
            elif cmd == "set_poof_sfx":
                eng.poof_sfx_enabled = bool(cmd_obj.get("enabled", True))
                status_dirty.set()
            elif cmd == "set_input":
                raw_in = cmd_obj.get("name")
                eng.input_device_name = raw_in.strip()[:96] if isinstance(raw_in, str) and raw_in.strip() else None
                if eng.enabled or eng.monitor_enabled:
                    eng.start_async(allow_monitor_only=not eng.enabled)
                status_dirty.set()
            elif cmd == "set_output":
                raw_out = cmd_obj.get("name")
                eng.output_device_name = raw_out.strip()[:96] if isinstance(raw_out, str) and raw_out.strip() else None
                if eng.enabled:
                    eng.start_async()
                status_dirty.set()
            elif cmd == "trigger_poof":
                eng.trigger_poof_sfx()
            elif cmd == "test_voice":
                secs = float(cmd_obj.get("seconds", 3.5))
                eng.run_voice_test_async(secs)
            elif cmd == "add_custom_voice":
                path = cmd_obj.get("path")
                lbl = cmd_obj.get("label")
                if isinstance(path, str) and path.strip():
                    eng.import_custom_voice_async(path, label=lbl if isinstance(lbl, str) else None)
            elif cmd == "record_custom_voice":
                lbl = str(cmd_obj.get("label") or "Custom Voice")[:28]
                secs = float(cmd_obj.get("seconds", 8.0))
                eng.record_custom_voice_async(lbl, seconds=secs)
            elif cmd == "delete_custom_voice":
                slug = cmd_obj.get("slug")
                if isinstance(slug, str) and slug.strip():
                    if eng.delete_custom_voice(slug.strip()):
                        _on_cfg()
                    status_dirty.set()
            elif cmd == "ping":
                status_dirty.set()
    finally:
        stop_evt.set()
        eng.stop(notify=False, shutdown=True)
        pump_thr.join(timeout=0.3)
    return 0


class VoiceWorkerClient:
    """Lazy-spawning subprocess proxy matching VoiceEngine's API with zero video-GIL contention."""

    def __init__(
        self,
        voices_dir: Path,
        on_status_change: Callable[[], None] | None = None,
        on_notice: Callable[[str, str], None] | None = None,
        on_config_change: Callable[[], None] | None = None,
    ) -> None:
        self.voices_dir = Path(voices_dir)
        self.store = CustomVoiceStore(self.voices_dir)
        self._on_status_change = on_status_change
        self._on_notice = on_notice
        self._on_config_change = on_config_change

        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._reader_thr: threading.Thread | None = None
        self._closed = False

        # Mirrored local config & live status from subprocess
        self.preset = "narrator"
        self.poof_sfx_enabled = True
        self.input_device_name: str | None = None
        self.output_device_name: str | None = None
        self.enabled = False
        self.starting = False
        self.monitor_enabled = False
        self.ready = False
        self._remote_status: dict[str, Any] = {}
        self._idle_devices_cache: tuple[float, list[str], list[str]] | None = None

    def _ensure_worker(self) -> bool:
        with self._lock:
            if self._closed:
                return False
            if self._proc is not None and self._proc.poll() is None:
                return True
            env = os.environ.copy()
            env["PYTHONUNBUFFERED"] = "1"
            cmd = [sys.executable, "-s", "-u", "-m", "vanish_cam.voice_worker", "--voices-dir", str(self.voices_dir)]
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=None,  # inherit parent stderr so logs go to vanishcam.log cleanly
                    text=True,
                    bufsize=1,
                    env=env,
                )
            except Exception as exc:
                LOG.warning("Failed to spawn voice_worker: %s", exc)
                if self._on_notice:
                    self._on_notice("error", f"Could not start audio engine: {exc}")
                return False
            self._proc = proc
            self._reader_thr = threading.Thread(target=self._read_loop, args=(proc,), name="voice-client-rx", daemon=True)
            self._reader_thr.start()
            # Sync current settings immediately into freshly spawned audio worker
            self._send_locked({"cmd": "set_preset", "preset": self.preset, "silent": True})
            self._send_locked({"cmd": "set_poof_sfx", "enabled": self.poof_sfx_enabled})
            if self.input_device_name:
                self._send_locked({"cmd": "set_input", "name": self.input_device_name})
            if self.output_device_name:
                self._send_locked({"cmd": "set_output", "name": self.output_device_name})
            return True

    def _send_locked(self, payload: dict[str, Any]) -> None:
        if self._proc is None or self._proc.poll() is not None or self._proc.stdin is None:
            return
        try:
            self._proc.stdin.write(json.dumps(payload, separators=(",", ":")) + "\n")
            self._proc.stdin.flush()
        except OSError:
            pass

    def _send(self, payload: dict[str, Any], *, spawn: bool = False) -> None:
        if spawn:
            if not self._ensure_worker():
                return
        with self._lock:
            self._send_locked(payload)

    def _read_loop(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            if not line.startswith(_PREFIX):
                continue
            try:
                evt = json.loads(line[len(_PREFIX) :])
            except json.JSONDecodeError:
                continue
            etype = evt.get("type")
            if etype == "status":
                data = evt.get("data")
                if isinstance(data, dict):
                    with self._lock:
                        self._remote_status = data
                        self.enabled = bool(data.get("voice_enabled", False))
                        self.starting = bool(data.get("voice_starting", False))
                        self.ready = bool(data.get("voice_ready", False))
                        self.monitor_enabled = bool(data.get("voice_monitor", False))
                        vp = data.get("voice_preset")
                        if isinstance(vp, str) and vp:
                            self.preset = vp
                    if self._on_status_change:
                        self._on_status_change()
            elif etype == "notice":
                if self._on_notice:
                    self._on_notice(str(evt.get("level", "info")), str(evt.get("message", "")))
            elif etype == "config_change":
                if self._on_config_change:
                    self._on_config_change()

        # Worker exited -> reset active flags cleanly
        with self._lock:
            if self._proc is proc:
                self._proc = None
                self.enabled = False
                self.starting = False
                self.ready = False
                self.monitor_enabled = False
                self._remote_status = {}
        if not self._closed and self._on_status_change:
            self._on_status_change()

    def set_preset(self, preset: str, silent: bool = False) -> bool:
        valid = preset in VALID_STUDIO_PRESETS or (
            preset.startswith("ai:") and _builtin_ai_voice_path(preset.split(":", 1)[1]) is not None
        ) or (
            preset.startswith("custom:") and self.store.get_clip_path(preset.split(":", 1)[1]) is not None
        )
        if not valid:
            return False
        self.preset = preset
        self._send({"cmd": "set_preset", "preset": preset, "silent": silent}, spawn=False)
        if not silent and self._on_status_change:
            self._on_status_change()
        return True

    def start_async(self) -> None:
        self.starting = True
        self._send({"cmd": "start"}, spawn=True)

    def stop(self, notify: bool = True, shutdown: bool = False) -> None:
        with self._lock:
            if shutdown:
                self._closed = True
            proc = self._proc
            if proc is not None and proc.poll() is None:
                self._send_locked({"cmd": "quit" if shutdown else "stop"})
                if shutdown and proc.stdin is not None:
                    try:
                        proc.stdin.close()
                    except OSError:
                        pass
            if shutdown:
                self._proc = None
            self.enabled = False
            self.starting = False
            self.ready = False
            self.monitor_enabled = False
        if shutdown and proc is not None:
            try:
                proc.wait(timeout=0.6)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=0.4)
                except subprocess.TimeoutExpired:
                    proc.kill()
        if notify and not shutdown and self._on_status_change:
            self._on_status_change()

    def set_monitor(self, enabled: bool) -> None:
        self.monitor_enabled = bool(enabled)
        self._send({"cmd": "set_monitor", "enabled": bool(enabled)}, spawn=bool(enabled))

    def set_input_device(self, name: str | None) -> None:
        self.input_device_name = name
        self._send({"cmd": "set_input", "name": name or ""}, spawn=False)

    def set_output_device(self, name: str | None) -> None:
        self.output_device_name = name
        self._send({"cmd": "set_output", "name": name or ""}, spawn=False)

    def set_poof_sfx(self, enabled: bool) -> None:
        self.poof_sfx_enabled = bool(enabled)
        self._send({"cmd": "set_poof_sfx", "enabled": bool(enabled)}, spawn=False)

    def trigger_poof_sfx(self) -> None:
        if self.poof_sfx_enabled and (self.ready or self.monitor_enabled):
            self._send({"cmd": "trigger_poof"}, spawn=False)

    def run_voice_test_async(self, seconds: float = 3.5) -> None:
        self._send({"cmd": "test_voice", "seconds": seconds}, spawn=True)

    def import_custom_voice_async(self, src_path: str, label: str | None = None) -> None:
        with self._lock:
            worker_running = self._proc is not None and self._proc.poll() is None
        if worker_running:
            self._send({"cmd": "add_custom_voice", "path": src_path, "label": label}, spawn=False)
            return

        def _local_import() -> None:
            try:
                clip = self.store.import_clip(src_path, label=label)
                self.preset = f"custom:{clip.slug}"
                if self._on_config_change:
                    self._on_config_change()
                if self._on_notice:
                    self._on_notice("info", f"Added custom voice: {clip.label}")
            except Exception as exc:
                if self._on_notice:
                    self._on_notice("error", str(exc))
            finally:
                if self._on_status_change:
                    self._on_status_change()

        threading.Thread(target=_local_import, name="vanish-voice-import", daemon=True).start()

    def record_custom_voice_async(self, label: str, seconds: float = 8.0) -> None:
        self._send({"cmd": "record_custom_voice", "label": label, "seconds": seconds}, spawn=True)

    def delete_custom_voice(self, slug: str) -> bool:
        with self._lock:
            worker_running = self._proc is not None and self._proc.poll() is None
        if worker_running:
            self._send({"cmd": "delete_custom_voice", "slug": slug}, spawn=False)
            if self.preset == f"custom:{slug}":
                self.preset = "narrator"
            return True
        deleted = self.store.delete_clip(slug)
        if deleted:
            if self.preset == f"custom:{slug}":
                self.preset = "narrator"
            if self._on_status_change:
                self._on_status_change()
        return deleted

    def _idle_devices(self) -> tuple[list[str], list[str]]:
        now = time.monotonic()
        if self._idle_devices_cache is not None and (now - self._idle_devices_cache[0]) < 8.0:
            return self._idle_devices_cache[1], self._idle_devices_cache[2]
        # Query without opening any stream; returns physical inputs & virtual outputs
        ins: list[str] = []
        vouts: list[str] = []
        try:
            from vanish_cam.voice import _sd, is_virtual_input_name, is_virtual_output_name
            sd = _sd()
            if sd is not None:
                for d in sd.query_devices():
                    n = str(d.get("name", ""))
                    if int(d.get("max_input_channels", 0)) > 0 and not is_virtual_input_name(n) and n not in ins:
                        ins.append(n)
                    if int(d.get("max_output_channels", 0)) > 0 and is_virtual_output_name(n) and n not in vouts:
                        vouts.append(n)
        except Exception:
            pass
        self._idle_devices_cache = (now, ins[:8], vouts[:8])
        return ins[:8], vouts[:8]

    def status_dict(self) -> dict[str, Any]:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None and self._remote_status:
                return dict(self._remote_status)
        ins, vouts = self._idle_devices()
        return {
            "voice_enabled": False,
            "voice_starting": False,
            "voice_ready": False,
            "voice_preset": self.preset,
            "voice_poof_sfx": self.poof_sfx_enabled,
            "voice_monitor": False,
            "voice_input_device": self.input_device_name,
            "voice_output_device": self.output_device_name if self.output_device_name in vouts else None,
            "voice_has_virtual_mic": bool(vouts),
            "voice_ai_available": _check_onnx_available(),
            "voice_ai_loading": False,
            "voice_testing": False,
            "voice_recording": False,
            "voice_error": None,
            "voice_warning": None,
            "voice_in_level": 0.0,
            "voice_out_level": 0.0,
            "voice_builtin_ai": [
                {"slug": s, "label": lbl}
                for s, lbl, _ in BUILTIN_AI_VOICES
                if _builtin_ai_voice_path(s) is not None
            ],
            "voice_custom_clips": [{"slug": c.slug, "label": c.label} for c in self.store.list_clips()],
            "voice_inputs": ins,
            "voice_outputs": vouts,
        }


if __name__ == "__main__":
    raise SystemExit(main())
