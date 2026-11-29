"""Build identity, shown in the app header and at /api/version so the running build is never in doubt.

ONE STUDIO carries its own version; CORE_VERSION names the Forms Lab knowledge core it was built on, so imported
Forms Lab runs can be compared like for like.
"""
VERSION = "1.8.1"
CORE_VERSION = "2.6.3"
NAME = f"AutoBonds Studio {VERSION} — organisation-first office and consolidated actions (build 7.1), on the Forms Lab {CORE_VERSION} core"
BUILD = f"{VERSION}+core{CORE_VERSION}"
