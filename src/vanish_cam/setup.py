"""Cross-platform MediaPipe model downloader with SHA-256 verification.

Uses ONLY the Python standard library (zero OpenCV/MediaPipe import overhead).
Works identically on macOS, Windows, and Linux.
"""

from __future__ import annotations

import hashlib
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


def main() -> int:
    try:
        dest = ensure_models()
        print(f"All VanishCam models verified in {dest}")
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
