# 2.0 P0: every Word document Studio renders is XML-safe at the rendering boundary (app/xml_safe.py)
try:
    from .xml_safe import install as _xml_safe
    _xml_safe()
except Exception:  # noqa: BLE001 - python-docx absent: nothing renders Word documents
    pass
