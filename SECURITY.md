# Security Policy

## Supported Versions

Security fixes are applied to the latest release on the `main` branch.

## Privacy & Security Guarantees

VanishCam is designed to run 100% locally with a minimal attack surface:

- **Zero microphone access:** `NSMicrophoneUsageDescription` is intentionally absent from the macOS app bundle (enforced by automated tests), and no audio capture libraries are bundled.
- **Zero telemetry or cloud calls:** All computer vision inference, person segmentation, and 3D volumetric compositing execute strictly offline.
- **Model integrity verification:** Vision model files are verified against pinned SHA-256 hashes on download and at engine startup.
- **Opt-in call-leave safety:** Automatically leaving a meeting after vanishing is disabled by default, verifies the target meeting app is frontmost, and uses explicit UI element inspection on macOS rather than blind keystrokes.

## Reporting a Vulnerability

Please report security issues privately using [GitHub Security Advisories](https://github.com/Virtualriotc/Vanish-cam/security/advisories/new) rather than opening a public issue. Include reproduction steps and your macOS/Windows/Linux version.
