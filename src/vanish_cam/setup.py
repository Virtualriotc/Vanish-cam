"""Cross-platform MediaPipe model downloader with SHA-256 verification.

Uses ONLY the Python standard library (zero OpenCV/MediaPipe import overhead).
Works identically on macOS, Windows, and Linux.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import os
import shutil
import ssl
import sys
import tempfile
import urllib.request
from pathlib import Path

from vanish_cam.models_manifest import (
    EXPECTED_MODEL_SHA256,
    MODEL_URLS,
    default_models_dir,
)


VOICE_MODEL_BASE_URL = "https://huggingface.co/moonbox-dev/MeanVC2-ONNX/resolve/main/int8"
VOICE_STREAM_MODELS: dict[str, str] = {
    "content_160ms.onnx": "b0fbc32e871eb5fc8d2d5919ca0e53f7ee2840065e0990316bcc181e27203af4",
    "dit_120ms.onnx": "1d2bb292220ac718efba40cf4fdf8175d330efd6273970774038b46a35682dea",
    "vocoder.onnx": "8f1153cee321abc3e684744390f0f1c41848c9fa0038af34fc9be2ef0f4fc0f2",
}
VOICE_SPEAKER_MODEL: tuple[str, str] = (
    "speaker.onnx",
    "24764e4095c917db72078cf8490947a0d623a61e078b72dbfb8efbc8d76f2b46",
)


def default_voice_models_dir() -> Path:
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "VanishCam"
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming")) / "VanishCam"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")) / "vanish-cam"
    return base / "models" / "meanvc2"


def ensure_voice_models(
    models_dir: Path | None = None,
    include_speaker: bool = False,
    on_progress: object = None,
) -> Path:
    """Download & SHA-256 verify MeanVC2-ONNX int8 streaming voice models (~98 MB core)."""
    dest_dir = models_dir or default_voice_models_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)
    targets = dict(VOICE_STREAM_MODELS)
    if include_speaker:
        targets[VOICE_SPEAKER_MODEL[0]] = VOICE_SPEAKER_MODEL[1]

    for name, expected in targets.items():
        dest = dest_dir / name
        if dest.is_file() and _sha256_file(dest) == expected:
            continue
        if callable(on_progress):
            on_progress(f"Downloading streaming AI voice model ({name})…")
        else:
            print(f"Downloading {name}...")
        fd, tmp_name = tempfile.mkstemp(dir=str(dest_dir), prefix=f".{name}.", suffix=".download")
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            _download_with_timeout(f"{VOICE_MODEL_BASE_URL}/{name}", tmp_path, timeout=180.0)
            actual = _sha256_file(tmp_path)
            if actual != expected:
                raise RuntimeError(f"SHA-256 mismatch for {name}: got {actual}, expected {expected}")
            os.replace(tmp_path, dest)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
    return dest_dir


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi  # type: ignore[import-not-found]

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _download_with_timeout(url: str, dest: Path, timeout: float = 60.0) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "VanishCam-Setup/0.3"})
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
        with dest.open("wb") as out:
            shutil.copyfileobj(resp, out, length=1 << 16)


def ensure_models(models_dir: Path | None = None) -> Path:
    dest_dir = models_dir or default_models_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)

    for name, url in MODEL_URLS.items():
        expected = EXPECTED_MODEL_SHA256[name]
        dest = dest_dir / name
        if dest.exists() and _sha256_file(dest) == expected:
            print(f"OK (verified): {name}")
            continue

        print(f"Downloading {name}...")
        fd, tmp_name = tempfile.mkstemp(dir=str(dest_dir), prefix=f".{name}.", suffix=".download")
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            _download_with_timeout(url, tmp_path, timeout=60.0)
            actual = _sha256_file(tmp_path)
            if actual != expected:
                raise RuntimeError(
                    f"SHA-256 mismatch for {name}: got {actual}, expected {expected}"
                )
            os.replace(tmp_path, dest)
            print(f"Verified: {name}")
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    return dest_dir


def check_environment(models_dir: Path | None = None) -> dict[str, bool]:
    """Print a concise human- and agent-readable readiness check (no network calls)."""
    dest_dir = models_dir or default_models_dir()
    models_ok = all(
        (dest_dir / name).is_file() and _sha256_file(dest_dir / name) == sha
        for name, sha in EXPECTED_MODEL_SHA256.items()
    )

    if sys.platform == "darwin":
        obs_ok = (
            Path("/Applications/OBS.app").exists()
            or Path("/Library/CoreMediaIO/Plug-Ins/DAL/obs-mac-virtualcam.plugin").exists()
            or (Path.home() / "Applications" / "OBS.app").exists()
        )
        hal = Path("/Library/Audio/Plug-Ins/HAL")
        vmic_on_disk = hal.is_dir() and any(
            any(h in p.name.lower() for h in ("blackhole", "vbcable", "vb-cable", "soundflower", "loopback"))
            for p in hal.iterdir()
        )
        live: bool | None = None
        try:
            from vanish_cam.voice import has_live_virtual_mic

            live = has_live_virtual_mic()
        except Exception:
            live = None
        vmic_ok = live if live is not None else vmic_on_disk
        obs_hint = "brew install --cask obs  (then enable OBS Camera Extension in System Settings)"
        vmic_hint = (
            "sudo killall -9 coreaudiod  (BlackHole is installed on disk; reload CoreAudio once)"
            if (vmic_on_disk and live is False)
            else "brew install blackhole-2ch && sudo killall -9 coreaudiod"
        )
    elif sys.platform == "win32":
        pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        obs_ok = (pf / "obs-studio" / "bin" / "64bit" / "obs64.exe").exists()
        try:
            from vanish_cam.voice import has_live_virtual_mic

            vmic_ok = bool(has_live_virtual_mic())
        except Exception:
            vmic_ok = False
        obs_hint = "winget install OBSProject.OBSStudio"
        vmic_hint = "winget install VB-Audio.VBCABLE  (then pick 'CABLE Output' as Mic in Teams/Zoom)"
    else:
        obs_ok = Path("/dev/video2").exists() or shutil.which("v4l2-ctl") is not None
        vmic_ok = shutil.which("pactl") is not None
        obs_hint = "sudo apt install v4l2loopback-dkms && sudo modprobe v4l2loopback exclusive_caps=1"
        vmic_hint = "pactl load-module module-null-sink sink_name=VanishMic"

    ffmpeg_ok = shutil.which("ffmpeg") is not None
    ort_ok = importlib.util.find_spec("onnxruntime") is not None
    vdir = default_voice_models_dir()
    vmodels_ok = all((vdir / name).is_file() for name in VOICE_STREAM_MODELS)
    ai_ok = ort_ok and vmodels_ok

    print("\nVanishCam Readiness Check:")
    print(f"  [{'OK' if models_ok else 'ACTION'}]   Vision models (SHA-256 verified)" + ("" if models_ok else " -> uv run vanish-cam-setup"))
    print(f"  [{'OK' if obs_ok else 'ACTION'}]   Virtual Camera driver (Teams/Zoom video)" + ("" if obs_ok else f" -> {obs_hint}"))
    print(f"  [{'OK' if vmic_ok else 'OPTIONAL'}] Virtual Mic driver (Teams/Zoom voice)" + ("" if vmic_ok else f" -> {vmic_hint}"))
    print(f"  [{'OK' if ffmpeg_ok else 'OPTIONAL'}] ffmpeg (import .mp3/.m4a voice clips)" + ("" if ffmpeg_ok else " -> brew install ffmpeg"))
    print(f"  [{'OK' if ai_ok else 'OPTIONAL'}] Streaming AI Voice (MeanVC2-ONNX)" + ("" if ai_ok else " -> uv run vanish-cam-setup --voice-models"))
    return {
        "models": models_ok,
        "vcam": obs_ok,
        "vmic": vmic_ok,
        "ffmpeg": ffmpeg_ok,
        "voice_ai": ai_ok,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download/verify VanishCam models and check system readiness.")
    parser.add_argument("--check", action="store_true", help="Only run local readiness check (no downloads)")
    parser.add_argument("--voice-models", action="store_true", help="Also download 98 MB MeanVC2-ONNX streaming AI voice models")
    parser.add_argument("--speaker-encoder", action="store_true", help="Also download 336 MB custom 10s voice speaker encoder")
    args = parser.parse_args(argv)
    try:
        if args.check:
            res = check_environment()
            return 0 if res["models"] else 1
        dest = ensure_models()
        print(f"All VanishCam vision models verified in {dest}")
        if args.voice_models or args.speaker_encoder:
            vdest = ensure_voice_models(include_speaker=args.speaker_encoder)
            print(f"All streaming AI voice models verified in {vdest}")
        check_environment(dest)
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
