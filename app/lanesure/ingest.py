"""Read every file under DATA_DIR/documents, whatever it is called, and return Docs ready to index.

Run order matters only for protected files: plain files are read first, so a password issued in the data room (for
example in an IT service desk export) can be tried on a protected PDF. Such secrets are redacted before indexing.
"""
import hashlib
import re
import time
from pathlib import Path

from . import config, injection, masking
from .documents import Doc, chunk, classify
from .readers import READERS, Raw, sniff_kind

QUOTED = re.compile(r"[\"“”'‘’]([^\"“”'‘’\n]{6,40})[\"“”'‘’]")


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _password_candidates(raw):
    """Quoted strings on lines that talk about a password."""
    found = []
    for line in (raw.text or "").splitlines():
        if "password" in line.lower():
            found += [m.group(1).strip() for m in QUOTED.finditer(line)]
    return [f for f in found if not f.lower().startswith(("do not", "password"))]


def ingest(docs_dir=None, log=print):
    docs_dir = Path(docs_dir or config.DOCS_DIR)
    t0 = time.time()
    files = sorted(p for p in docs_dir.rglob("*") if p.is_file() and not p.name.startswith("."))
    raws = {}
    passwords = []
    plain = [p for p in files if sniff_kind(p) != ".pdf"]
    pdfs = [p for p in files if sniff_kind(p) == ".pdf"]
    docs = []
    for path in plain + pdfs:
        kind = sniff_kind(path)
        reader = READERS.get(kind)
        sha = _sha(path)
        rel = path.relative_to(docs_dir).as_posix()
        if reader is None:
            raw = Raw(reader="unsupported", status="unreadable", notes=[f"no reader for {kind or 'this file type'}"])
        else:
            try:
                raw = reader(path, sha, passwords) if kind == ".pdf" else reader(path, sha)
            except Exception as e:  # one bad file must never stop the service
                raw = Raw(reader=reader.__name__, status="unreadable",
                          notes=[f"could not be read: {type(e).__name__}: {str(e)[:150]}"])
        if raw.text and _garbled(raw.text) and raw.status != "unreadable":
            raw.status = "unreadable"
            raw.notes.append("the recovered text is garbled (broken font encoding), so the document cannot be read")
        passwords += _password_candidates(raw)
        raws[rel] = raw
        doc = Doc(file=path.name, relpath=rel, sha=sha, kind=kind, reader=raw.reader, raw=raw, text=raw.text or "",
                  notes=list(raw.notes), flags=list(raw.flags))
        docs.append(doc)

    secrets = set(passwords)
    for r in raws.values():
        secrets.update(r.secrets)

    for doc in docs:
        classify(doc)
        # secrets out, ID numbers masked, planted instructions split off: the index only ever holds the safe copy
        text = doc.text
        for s in secrets:
            text = text.replace(s, "[REDACTED SECRET]")
        doc.text = masking.mask_document_text(text)
        if doc.raw and doc.raw.rows:
            doc.raw.rows = [{k: masking.mask_document_text(_redact(v, secrets)) for k, v in r.items()}
                            for r in doc.raw.rows]
        if doc.raw and doc.raw.pages:
            doc.raw.pages = [(l, masking.mask_document_text(_redact(t, secrets))) for l, t in doc.raw.pages]
        chunk(doc)
        planted = False
        for u in doc.units:
            u.text = masking.mask_document_text(_redact(u.text, secrets))
            cleaned, found = injection.clean(u.text)
            if found:
                u.text = cleaned
                planted = True
        if planted:
            doc.flags.append("planted_instruction")
            doc.notes.append("contains text addressed to AI tools; removed from the index copy")
            doc.authority = min(doc.authority, 5)
    by_status = {}
    for d in docs:
        by_status[d.status] = by_status.get(d.status, 0) + 1
    log(f"ingested {len(docs)} files in {time.time() - t0:.1f}s: {by_status}")
    for d in docs:
        if d.status in ("unreadable", "pending") or "partial" in d.flags:
            log(f"  {d.status:<10} {d.relpath}: {'; '.join(d.notes)[:160]}")
    return docs


def _garbled(text):
    """Text extracted through a broken font map comes out as spaced single letters or symbols."""
    sample = text[:4000]
    control = sum(1 for ch in sample if ord(ch) < 32 and ch not in "\n\r\t")
    if sample and control / len(sample) > 0.05:
        return True
    tokens = re.findall(r"\S+", sample)
    if len(tokens) < 20:
        return False
    single = sum(1 for t in tokens if len(t) == 1)
    wordlike = sum(1 for t in tokens if re.fullmatch(r"[A-Za-z][a-z]{2,}[.,;:]?", t))
    return single / len(tokens) > 0.45 and wordlike / len(tokens) < 0.25


def _redact(text, secrets):
    for s in secrets:
        text = (text or "").replace(s, "[REDACTED SECRET]")
    return text
