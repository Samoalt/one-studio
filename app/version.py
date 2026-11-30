"""Build identity, shown in the app header and at /api/version so the running build is never in doubt.

ONE STUDIO carries its own version; CORE_VERSION names the Forms Lab knowledge core it was built on, so imported
Forms Lab runs can be compared like for like.
"""
VERSION = "1.11.0"
CORE_VERSION = "2.6.3"
NAME = f"AutoBonds Studio {VERSION} — integrated Draft Factory (integration candidate): canonical financial and commercial binding, qualification packages, specialist documents and independent assurance, on the Forms Lab {CORE_VERSION} core"
BUILD = f"{VERSION}+core{CORE_VERSION}"


def _commit() -> tuple[str, str]:
    """(commit, branch) of the running code: BUILD_COMMIT written into the Docker image, else the git checkout."""
    import pathlib
    import subprocess
    root = pathlib.Path(__file__).resolve().parent.parent
    f = root / "BUILD_COMMIT"
    if f.is_file():
        parts = (f.read_text().split() + ["", ""])[:2]
        return parts[0], parts[1]
    try:
        c = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, timeout=5).stdout.strip()
        b = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=root, capture_output=True, text=True, timeout=5).stdout.strip()
        return c or "unknown", b
    except Exception:  # noqa: BLE001
        return "unknown", ""


COMMIT, BRANCH = _commit()
