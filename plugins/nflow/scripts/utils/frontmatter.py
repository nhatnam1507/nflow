"""The '- Key: value' header of a plan.md."""
import re

PHASE_LINE = re.compile(r"^- Phase:(.*)$", re.M)
PHASE_VALUE = re.compile(r"[1-9][0-9]*")
APPROVED = re.compile(r"^- Status: approved\s*$", re.M)


def header_end(lines):
    return next((i for i, l in enumerate(lines) if l.startswith("## ")), len(lines))


def header(text):
    lines = text.splitlines()
    return "\n".join(lines[:header_end(lines)])


def read_phase(text):
    """(phase, error) from the header's '- Phase: <int>' line; (None, None) if absent."""
    m = PHASE_LINE.search(header(text))
    if not m:
        return None, None
    value = m.group(1)
    if not (value.startswith(" ") and PHASE_VALUE.fullmatch(value.strip())):
        return None, "header '- Phase:' must be a positive integer, e.g. '- Phase: 2'"
    return int(value), None


def plan_phase(text):
    """The header's phase, or 1 when the line is absent or invalid."""
    return read_phase(text)[0] or 1


def is_approved(text):
    """True when the header has '- Status: approved'."""
    return bool(APPROVED.search(header(text)))
