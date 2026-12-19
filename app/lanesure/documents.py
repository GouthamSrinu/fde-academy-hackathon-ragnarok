"""Turn raw text into a Doc: what kind of document it is, whether it is in force, and its chunks by legal unit.

Everything here is decided from the document's own words first (title lines, "Version", "Effective", "DRAFT",
"Circular LS/CL/...", "Region ..."), with the folder name only as a hint. A judge's changed data room with renamed
files must still be understood.
"""
import hashlib
import re
from dataclasses import dataclass, field
from datetime import date

MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                      "september", "october", "november", "december"], 1)}
DATE_RE = re.compile(r"\b(\d{1,2})\s+(January|February|March|April|May|June|July|August|September|October|November|"
                     r"December)\s+(\d{4})\b", re.I)


def parse_date(s):
    m = DATE_RE.search(s or "")
    if not m:
        m2 = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", s or "")
        if m2:
            return date(int(m2.group(1)), int(m2.group(2)), int(m2.group(3)))
        m3 = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b", s or "")
        if m3:
            y = int(m3.group(3))
            return date(y + 2000 if y < 100 else y, int(m3.group(2)), int(m3.group(1)))
        return None
    return date(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1)))


def all_dates(s):
    return [date(int(y), MONTHS[mo.lower()], int(d)) for d, mo, y in DATE_RE.findall(s or "")]


def fmt_date(d):
    return f"{d.day} {d.strftime('%B')} {d.year}" if d else ""


@dataclass
class Unit:
    locator: str
    text: str
    status: str = ""          # overrides the document status (a proposed tracked change, a superseded sheet)


@dataclass
class Doc:
    file: str
    relpath: str
    sha: str
    kind: str
    reader: str = ""
    doc_type: str = "other"
    title: str = ""
    status: str = "in_force"  # in_force, draft, archived, proposed, superseded, unreadable, partial, pending, noise
    owner: str = "lanesure"
    acl: str = "all"          # all, staff, manager
    region: str = "all"
    version: str = ""
    issued: date | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    authority: int = 50
    text: str = ""
    units: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    flags: list = field(default_factory=list)
    raw: object = None


# ---------------------------------------------------------------- classification

AUTHORITY = {"wording": 100, "addon_wording": 98, "rate_table": 90, "rate_card": 90, "circular": 92, "manual": 85,
             "sop": 85, "grievance_policy": 85, "surveyor_guidelines": 85, "labour_rate_card": 88,
             "garage_register": 80, "bulletin": 70, "memo": 75, "approval_email": 55, "transcript": 50,
             "recording": 50, "field_note": 60, "chat": 55, "letter": 60, "fax": 40, "audit": 50, "siu": 70,
             "it_ticket": 20, "faq": 20, "brochure": 15, "notice": 5, "archive_note": 5, "other": 30}


def classify(doc):
    t = doc.text or ""
    head = t[:600].lower()
    rel = doc.relpath.lower()
    name = doc.file.lower()
    lines = [l.strip() for l in t.splitlines() if l.strip()]
    doc.title = (lines[0] if lines else "")[:120]
    # the title block (first lines) decides; the body often mentions other document types
    title = " ".join(lines[:6]).lower()

    def first(rules, where):
        for dtype, pat in rules:
            if re.search(pat, where):
                return dtype
        return None

    TITLE_RULES = [
        ("archive_note", r"claims document archive"),
        ("bulletin", r"weekly bulletin"),
        ("addon_wording", r"add-on wording|add-on covers for"),
        ("rate_card", r"rate card addendum"),
        ("siu", r"\bsiu case|special investigation"),
        ("audit", r"\baudit report|\bgarage audit"),
        ("memo", r"\bmemo\s+[a-z]{1,3}-?\d"),
        ("circular", r"circular\s+ls/cl/\d{4}/\d+"),
        ("wording", r"policy wording"),
        ("manual", r"motor claims manual"),
        ("sop", r"standard operating procedure"),
        ("circular", r"\bcircular\b"),
        ("faq", r"frequently asked questions"),
        ("grievance_policy", r"grievance redressal policy"),
        ("surveyor_guidelines", r"surveyor guidelines"),
        ("siu", r"\bsiu\b"),
        ("audit", r"\baudit\b"),
        ("field_note", r"field note"),
        ("chat", r"claims chat|\bchat\b"),
        ("transcript", r"transcript"),
        ("notice", r"facilities|office notice|\bnotice\b"),
        ("brochure", r"brochure"),
        ("letter", r"authoris|authoriz|dear sir|dear madam|yours faithfully"),
        ("fax", r"\bfax\b"),
    ]
    if doc.kind == ".xlsx":
        sheets = " ".join(s["name"].lower() for s in (doc.raw.sheets if doc.raw else []))
        doc.doc_type = ("rate_table" if ("depreciation" in sheets or "approval_limits" in sheets) else
                        "garage_register" if ("network" in sheets or "garage" in t[:300].lower()) else
                        "labour_rate_card" if ("multiplier" in sheets or re.search(r"rates_\d{4}", sheets)) else "other")
    elif doc.kind == ".csv":
        hdr = " ".join(doc.raw.header).lower() if doc.raw else ""
        doc.doc_type = ("approval_email" if ("subject" in hdr and "claim_no" in hdr) else
                        "it_ticket" if "ticket" in hdr else "other")
    elif doc.kind in (".wav", ".mp3", ".m4a", ".ogg"):
        doc.doc_type = "recording"
    else:
        doc.doc_type = (first(TITLE_RULES, title) or first(TITLE_RULES, head) or
                        first([("chat", r"chat"), ("letter", r"letter"), ("fax", r"fax"), ("field_note", r"field"),
                               ("siu", r"siu")], rel) or "other")
        if doc.doc_type == "letter" and "fax" in rel:
            doc.doc_type = "fax"

    # whose document: another insurer's papers are never a source of LaneSure's rules
    other = re.search(r"\b([A-Z][a-z]+ (?:General|Health|Life) Insurance)\b", t[:1500])
    if ("lanesure" not in t[:1500].lower() and other) or "other_insurer" in rel or "other insurers" in rel.replace("_", " "):
        doc.owner = "other_insurer"

    # version and dates
    m = re.search(r"\bversion\s+(\d+(?:\.\d+)?)", t[:800], re.I)
    if m:
        doc.version = m.group(1)
    m = re.search(r"effective\s+(?:from\s+)?(\d{1,2}\s+\w+\s+\d{4})", t[:1200], re.I)
    if m:
        doc.effective_from = parse_date(m.group(1))
    m = re.search(r"\bdate:\s*(\d{1,2}\s+\w+\s+\d{4})", t[:800], re.I)
    if m:
        doc.issued = parse_date(m.group(1))
    if doc.doc_type == "bulletin":
        doc.issued = parse_date(t[:200])
    m = re.search(r"\b(?:to|subject):[^\n]*\bregion\s+([a-z]+-\d+)", t[:800], re.I)
    if m:
        doc.region = m.group(1).title()
    elif doc.doc_type == "memo":
        m = re.search(r"region\s+([a-z]+-\d+)", t[:400], re.I)
        if m:
            doc.region = m.group(1).title()

    # status
    if re.search(r"\bdraft\b", t[:400], re.I) or "_draft" in name:
        doc.status = "draft"
    if rel.startswith("_archive") or "/_archive/" in rel or "\\_archive\\" in rel:
        doc.status = "archived" if doc.status == "in_force" else doc.status
    if doc.doc_type in ("notice",):
        doc.status = "noise"
    if "under review" in t[:400].lower() or "under_review" in name:
        doc.status = "proposed"
    if doc.status == "draft" and doc.doc_type == "archive_note":
        doc.status = "archived"
    if doc.raw and doc.raw.status in ("unreadable", "partial", "pending"):
        doc.status = doc.raw.status if doc.raw.status != "partial" else doc.status
        if doc.raw.status == "partial":
            doc.flags.append("partial")

    # who may see it
    if doc.doc_type == "siu" or re.search(r"\b(restricted|claims managers only)\b", t[:600], re.I):
        doc.acl = "manager"
    elif doc.doc_type in ("approval_email", "transcript", "recording", "field_note", "chat", "letter", "fax", "audit",
                          "it_ticket"):
        # documents about other people's claims: staff only. Rules (manual, SOP, circulars...) may be explained to
        # anyone; customers are limited to their own records, not kept from the rules.
        doc.acl = "staff"

    doc.authority = AUTHORITY.get(doc.doc_type, 30)
    if doc.owner == "other_insurer" or doc.status in ("draft", "archived", "noise"):
        doc.authority = 0


# ---------------------------------------------------------------- chunking by legal unit

CLAUSE = re.compile(r"^(?P<id>[A-Z]\d{1,2}[A-Z]?)\s+(?=\S)")            # A2, C4A, F1, N2, R2, S1
SECTION = re.compile(r"^(?P<id>\d{1,2}\.\d{1,2})\s+(?=\S)")             # 4.6, 7.3
HEADING_NUM = re.compile(r"^(?P<id>\d{1,2})\.\s+(?P<title>[A-Z][^\n]{2,80})$")  # "4. Survey"
PARA = re.compile(r"^(?P<id>\d{1,2})\.\s+(?=\S)")                        # circular paragraphs "2. For these..."
HEAD = re.compile(r"^(?P<id>(?:Schedule|Annexure|Part|Section)\s+(?:[A-Z]{1,2}|\d{1,2}|[IVX]{1,4}))[.:](?:\s|$)")
ENDORSEMENT = re.compile(r"^(?P<id>E-\d{2})\b")


def _normalise(text):
    text = text.replace("Â ", " ").replace("\r", "")
    text = re.sub(r"\bE-\s*\n\s*(\d{2})\b", r"E-\1", text)            # "E-\n07" in table cells
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)                       # hyphenated line breaks
    text = re.sub(r"\n(?:LaneSure General Insurance Limited [^\n]*|Fictional document created[^\n]*)", "\n", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text


def chunk(doc):
    """Split a document into units the scorer can cite: clauses, sections, schedules, annexures, paragraphs, rows."""
    raw = doc.raw
    units = []
    if doc.doc_type == "bulletin" or (doc.kind == ".md" and doc.doc_type not in ("faq", "transcript")):
        units = _chunk_markdown(doc.text, bullets=True)
    elif doc.kind == ".md":
        units = _chunk_markdown(doc.text, bullets=False)
    elif raw and raw.sheets:
        for s in raw.sheets:
            status = "superseded" if (s["state"] == "veryHidden" or re.search(r"superseded", s["name"] + " ".join(
                str(c) for r in s["rows"] for c in r), re.I)) else ""
            body = "\n".join(" | ".join(str(c) for c in r) for r in s["rows"])
            label = f"sheet {s['name']}" + (f" ({s['state']})" if s["state"] != "visible" else "")
            units.append(Unit(label, f"Sheet {s['name']}\n{body}", status))
    elif raw and raw.rows:
        for i, r in enumerate(raw.rows, 1):
            key = r.get("claim_no") or r.get("ticket_id") or f"row {i}"
            units.append(Unit(f"row {i}" + (f" ({key})" if key != f"row {i}" else ""),
                              "; ".join(f"{k}: {v}" for k, v in r.items() if v)))
    elif raw and raw.segments:
        buf, start = [], None
        for s, e, txt in raw.segments:
            start = s if start is None else start
            buf.append(txt)
            if e - start >= 25:
                units.append(Unit(f"{_ts(start)}-{_ts(e)}", " ".join(buf)))
                buf, start = [], None
        if buf:
            units.append(Unit(f"{_ts(start)}-{_ts(raw.segments[-1][1])}", " ".join(buf)))
        units.insert(0, Unit("full transcript", raw.text))
    else:
        units = _chunk_legal(doc)
    if raw and raw.proposed:
        for idx, proposed_text, issued_text in raw.proposed:
            loc = _locate(units, issued_text) or f"paragraph {idx}"
            units.append(Unit(f"{loc} (tracked change, not accepted)",
                              f"PROPOSED (not in force): {proposed_text}\nAS ISSUED: {issued_text}", "proposed"))
    # drop exact duplicates (the manual prints one annexure twice)
    seen, out = set(), []
    for u in units:
        h = hashlib.sha1(re.sub(r"\W+", "", u.text.lower()).encode()).hexdigest()
        if u.text.strip() and h not in seen:
            seen.add(h)
            out.append(u)
    doc.units = out


def _ts(sec):
    sec = int(sec or 0)
    return f"{sec // 60:02d}:{sec % 60:02d}"


def _locate(units, text):
    for u in units:
        if text[:60] and text[:60] in u.text:
            return u.locator
    return None


def _chunk_markdown(text, bullets):
    units, heading, buf = [], "", []

    def flush():
        if buf:
            body = "\n".join(buf).strip()
            if body:
                units.append(Unit(heading or f"paragraph {len(units) + 1}", (heading + "\n" if heading else "") + body))
            buf.clear()

    n = 0
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("#"):
            flush()
            heading = s.lstrip("#").strip()
            continue
        if bullets and s.startswith(("- ", "* ")):
            flush()
            n += 1
            units.append(Unit(f"item {n}", (heading + "\n" if heading else "") + s[2:]))
            continue
        if not s:
            flush()
            continue
        buf.append(s)
    flush()
    return units


VALUE_ONLY = re.compile(r"^(?:\d+(?:\.\d+)?\s*%|nil|₹\s?[\d,]+|rs\.?\s?[\d,]+|approved|proposed.*|withdrawn.*)$",
                        re.I)


LONE_ID = re.compile(r"^(?:\d{1,2}\.\d{1,2}|[A-Z]\d{1,2}[A-Z]?|E-\d{2})$")


def join_cells(text):
    """PDF text comes out one cell per line: put a lone value back on its label's line, and a lone clause or
    section number ("4.6", "C4A") in front of the text that follows it."""
    out, pending = [], None
    for line in text.splitlines():
        s = line.strip()
        if pending is not None:
            if s:
                line, s = f"{pending} {s}", f"{pending} {s}"
                pending = None
            else:
                continue
        if s and LONE_ID.match(s):
            pending = s
            continue
        if out and s and VALUE_ONLY.match(s) and out[-1].strip():
            out[-1] = out[-1].rstrip() + " " + s
        else:
            out.append(line)
    if pending:
        out.append(pending)
    return "\n".join(out)


def _chunk_legal(doc):
    text = join_cells(_normalise(doc.text))
    lines = [l.strip() for l in text.splitlines()]
    units, cur_loc, cur, context = [], "preamble", [], ""
    in_annex_c = in_annex = False
    dt = doc.doc_type

    heading = ""

    def flush():
        body = "\n".join(cur).strip()
        if body:
            if heading and cur_loc.startswith(("clause", "section", "paragraph")) and heading not in body:
                body = f"({heading})\n{body}"
            units.append(Unit(cur_loc, body))
        cur.clear()

    in_contents = False
    for i, line in enumerate(lines):
        if not line:
            continue
        if line.lower() == "contents":
            in_contents = True
            continue
        if in_contents:
            # a table of contents lists headings; the body starts at the first numbered heading with a full stop
            if HEADING_NUM.match(line) or CLAUSE.match(line) or SECTION.match(line):
                in_contents = False
            else:
                continue
        m = HEAD.match(line)
        if m and len(line) < 120:
            flush()
            ident = m.group("id")
            label = ident.title() if not ident.isupper() else ident
            label = re.sub(r"^(Schedule|Annexure|Part|Section)\s+", lambda x: x.group(1).title() + " ", label)
            cur_loc = label
            context = line
            heading = line
            in_annex_c = bool(re.match(r"annexure\s+c\b", line, re.I))
            in_annex = in_annex or bool(re.match(r"annexure\b", line, re.I))
            cur.append(line)
            continue
        if in_annex_c and ENDORSEMENT.match(line):
            flush()
            cur_loc = f"Annexure C, endorsement {ENDORSEMENT.match(line).group('id')}"
            cur.append(context)
            cur.append(line)
            continue
        if dt in ("wording", "addon_wording", "grievance_policy", "surveyor_guidelines", "other") and CLAUSE.match(line):
            flush()
            cur_loc = f"clause {CLAUSE.match(line).group('id')}"
            cur.append(line)
            continue
        if dt in ("manual",) and SECTION.match(line) and not in_annex:
            flush()
            cur_loc = f"section {SECTION.match(line).group('id')}"
            cur.append(line)
            continue
        if dt in ("manual", "sop") and HEADING_NUM.match(line) and not in_annex:
            flush()
            hid = HEADING_NUM.match(line).group("id")
            cur_loc = f"section {hid}"
            context = line
            heading = line
            cur.append(line)
            continue
        if dt in ("circular", "memo", "rate_card", "siu", "audit", "letter", "fax") and PARA.match(line):
            flush()
            cur_loc = f"paragraph {PARA.match(line).group('id')}"
            cur.append(line)
            continue
        nxt = next((l for l in lines[i + 1:] if l), "")
        if len(line) < 80 and not line.endswith((".", ",", ";")) and line[:1].isupper() and (
                CLAUSE.match(nxt) or SECTION.match(nxt)):
            flush()
            heading = line  # a sub-heading such as "Nil Depreciation add-on (code ZD)"
            continue
        cur.append(line)
    flush()
    # very long units are split, keeping their locator
    out = []
    for u in units:
        if len(u.text) <= 1800:
            out.append(u)
            continue
        parts, buf = [], ""
        for para in u.text.split("\n"):
            if len(buf) + len(para) > 1500 and buf:
                parts.append(buf)
                buf = ""
            buf += para + "\n"
        if buf:
            parts.append(buf)
        for i, p in enumerate(parts, 1):
            out.append(Unit(u.locator if i == 1 else f"{u.locator} (part {i})", p.strip(), u.status))
    # whole-document unit for short single-subject documents (circulars, memos, letters)
    if dt in ("circular", "memo", "letter", "fax", "chat", "field_note", "rate_card", "audit", "siu", "brochure",
              "notice", "archive_note") and len(text) < 6000:
        out.insert(0, Unit("whole document", text.strip()))
    return out
