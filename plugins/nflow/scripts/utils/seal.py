"""Integrity seals for frozen archives, recorded in .archives.sha256."""
import hashlib

from utils.errors import NflowError

SEAL = ".archives.sha256"
JOURNAL = "journal.jsonl"


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_seal(d):
    """{name: digest} from .archives.sha256 lines '<digest>  <name>'."""
    seal_file = d / SEAL
    sealed = {}
    if seal_file.is_file():
        for line in seal_file.read_text(encoding="utf-8").splitlines():
            digest, _, name = line.partition("  ")
            if name:
                sealed[name] = digest
    return sealed


def seal(d, names):
    """Record names (relative to d, e.g. 'prd-p1.md')."""
    seal_file = d / SEAL
    listed = read_seal(d)
    new = []
    for name in names:
        digest = sha256(d / name)
        if name not in listed:
            new.append(f"{digest}  {name}\n")
        elif listed[name] != digest:
            raise NflowError("seal_mismatch", f"{name} changed since it was sealed")
    if new:
        _append(seal_file, new)


def _append(seal_file, lines):
    """Append seal lines, starting on a new line."""
    needs_newline = seal_file.is_file() and not seal_file.read_text(encoding="utf-8").endswith("\n")
    with seal_file.open("a", encoding="utf-8") as f:
        f.write(("\n" if needs_newline else "") + "".join(lines))


def _prefix_digest(d, size):
    """sha256 of the first size bytes of d/journal.jsonl, None when it is missing or shorter."""
    try:
        data = (d / JOURNAL).read_bytes()
    except OSError:
        return None
    return hashlib.sha256(data[:size]).hexdigest() if len(data) >= size else None


def seal_journal(d, size):
    """Record the first size bytes of journal.jsonl as 'journal.jsonl@<size>'."""
    digest = _prefix_digest(d, size)
    if digest is None:
        raise NflowError("seal_mismatch", f"{JOURNAL} is missing or shorter than {size} bytes")
    name = f"{JOURNAL}@{size}"
    listed = read_seal(d)
    if name in listed:
        if listed[name] != digest:
            raise NflowError("seal_mismatch", f"{name} changed since it was sealed")
        return
    _append(d / SEAL, [f"{digest}  {name}\n"])


def check_seal(d, archives):
    """Every archive is listed in .archives.sha256; every sealed file and journal prefix still hashes the same."""
    if not (d / SEAL).is_file():
        if archives:
            return [f"missing {SEAL} (archives must be written by plans/archive.py)"]
        return []
    sealed = read_seal(d)
    errs = [f"{f.name} is not sealed in {SEAL}" for f in archives if f.name not in sealed]
    for name, digest in sorted(sealed.items()):
        if "@" in name:
            _, _, size = name.partition("@")
            got = _prefix_digest(d, int(size)) if size.isdigit() else None
            if not size.isdigit():
                errs.append(f"{name} has a bad size in {SEAL}")
            elif got is None:
                errs.append(f"{name} is sealed but {JOURNAL} is missing or shorter")
            elif got != digest:
                errs.append(f"{name} changed since it was sealed")
            continue
        f = d / name
        if not f.is_file():
            errs.append(f"{name} is sealed but missing")
        elif sha256(f) != digest:
            errs.append(f"{name} changed since it was sealed")
    return errs
