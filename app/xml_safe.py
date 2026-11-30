"""2.0 P0: text written into Word documents is XML-safe at the one point python-docx turns a string into run content.

Tender and company text read from PDFs carries characters XML 1.0 forbids (form feeds, vertical tabs, NUL and other
control characters, unpaired surrogates); python-docx refuses them and a whole composition fails. At the rendering
boundary only - never in stored facts, answers or original evidence - a form feed or vertical tab becomes a line break,
every other forbidden character is dropped, and everything else (all valid Unicode, tabs, line breaks, mathematical
symbols) is kept exactly."""
import re

_BREAKS = str.maketrans({"\x0b": "\n", "\x0c": "\n"})
_FORBIDDEN = re.compile("[\x00-\x08\x0e-\x1f￾￿\ud800-\udfff]")


def clean(text):
    """The text as Word can hold it. Non-strings are returned unchanged."""
    if not isinstance(text, str):
        return text
    return _FORBIDDEN.sub("", text.translate(_BREAKS))


def install() -> None:
    """Apply clean() wherever python-docx writes run text (paragraphs, headings, runs, table cells, headers and
    footers all pass through this one appender). Idempotent."""
    from docx.oxml.text.run import _RunContentAppender
    if getattr(_RunContentAppender, "_studio_xml_safe", False):
        return
    original = _RunContentAppender.append_to_run_from_text.__func__

    def append_to_run_from_text(cls, r, text):
        return original(cls, r, clean(text))
    _RunContentAppender.append_to_run_from_text = classmethod(append_to_run_from_text)
    _RunContentAppender._studio_xml_safe = True
