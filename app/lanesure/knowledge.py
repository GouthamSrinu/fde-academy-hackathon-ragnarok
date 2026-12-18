"""Structured rules read out of the documents at start-up, so the rules engine never hardcodes a rate or a limit.

Each fact keeps the file and clause it came from, so an answer can cite it. If the judges' data room changes a rate,
a threshold or a circular, the change flows through here.
"""
import re
from dataclasses import dataclass, field
from datetime import date

from .documents import all_dates, fmt_date, join_cells, parse_date

WORDNUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
           "ten": 10}


def money(s):
    """'₹1,50,000' / 'Rs 1,60,000' / 'INR 2,500' -> 150000"""
    m = re.search(r"(?:₹|\brs\.?|\binr)\s*(\d[\d,]*)", s or "", re.I)
    return int(m.group(1).replace(",", "")) if m else None


def pct(s):
    s = (s or "").strip().lower()
    if s.startswith("nil"):
        return 0.0
    m = re.search(r"(\d+(?:\.\d+)?)\s*%", s)
    return float(m.group(1)) / 100 if m else None


@dataclass
class Wording:
    file: str
    version: str
    starts_from: date | None
    starts_to: date | None = None
    status: str = "in_force"
    groups: dict = field(default_factory=dict)     # "rubber, nylon and plastic parts" -> 0.4
    metal: list = field(default_factory=list)      # [(max_months or None, rate)]
    deductibles: list = field(default_factory=list)  # [(max_cc or None, amount)]
    intimation: str = ""                           # "48 hours"
    intimation_hours: float | None = None
    consumables_cap: int | None = None
    ctl_pct: float = 0.75
    schedule_locator: str = "Schedule A"


@dataclass
class Circular:
    file: str
    number: str
    issued: date | None
    subject: str
    to: str
    text: str
    paragraphs: dict = field(default_factory=dict)
    kind: str = "general"
    cities: list = field(default_factory=list)
    region: str = ""
    loss_from: date | None = None
    loss_to: date | None = None
    intimated_from: date | None = None
    intimated_before: date | None = None
    effective_from: date | None = None
    lapses_on: date | None = None
    relief_days: int | None = None
    photo_limit: int | None = None
    photo_cause: str = ""
    photo_payable_limit: int | None = None
    exec_limit: int | None = None
    manager_limit: int | None = None
    causes: str = ""
    withdraws: list = field(default_factory=list)
    withdrawn_from: date | None = None
    withdrawn_by: str = ""
    replaces_sop_photo: bool = False


@dataclass
class GarageEvent:
    when: date
    garage: str
    action: str   # suspended, reinstated, joined
    file: str
    text: str
    locator: str = "item 1"


class Knowledge:
    def __init__(self, docs):
        self.docs = docs
        self.wordings = []
        self.addendum = None
        self.addon = {"zd_claims": 2, "zd_excluded": ["tyre", "tube", "batter"], "zd_max_age_years": None,
                      "file": "", "ep_removes": "E4"}
        self.sop = {"exec_limit": None, "manager_limit": None, "photo_limit": None, "update": "", "file": ""}
        self.circulars = []
        self.garage_register = {}
        self.garage_register_date = None
        self.garage_register_file = ""
        self.garage_events = []
        self.manual = {"metro": [], "regions": {}, "night": (23, 5), "high_use_km": None, "towing_metro": None,
                       "towing_other": None, "endorsements": [], "file": ""}
        self.labour = {"rates": {}, "multipliers": {}, "file": "", "effective": ""}
        self.grievance = {"resolve_days": None, "ack_days": None, "escalation_days": None, "file": ""}
        for d in docs:
            try:
                self._read(d)
            except Exception as e:  # a surprising document must not stop start-up
                d.notes.append(f"rule extraction failed: {type(e).__name__}: {e}")
        self._link_circulars()
        self.garage_events.sort(key=lambda e: e.when)
        self.wordings.sort(key=lambda w: w.starts_from or date.min)

    # ------------------------------------------------------------ dispatch
    def _read(self, d):
        if d.status in ("pending", "unreadable") or d.owner != "lanesure":
            return
        t = d.text
        if d.doc_type == "wording":
            self._wording(d)
        elif d.doc_type == "rate_card":
            self._addendum(d)
        elif d.doc_type == "addon_wording":
            m = re.search(r"first\s+(\w+)\s+own-damage claims", t, re.I)
            if m:
                self.addon["zd_claims"] = WORDNUM.get(m.group(1).lower(), int(m.group(1)) if m.group(1).isdigit() else 2)
            m = re.search(r"N2\s+([^.]+?)\s+are not covered", t)
            if m:
                self.addon["zd_excluded_text"] = m.group(1)
            m = re.search(r"not more than\s+(\w+)\s+years old", t, re.I)
            if m:
                self.addon["zd_max_age_years"] = WORDNUM.get(m.group(1).lower(), None) or (
                    int(m.group(1)) if m.group(1).isdigit() else None)
            self.addon["file"] = d.file
        elif d.doc_type == "sop" and d.status == "in_force":
            self._sop(d)
        elif d.doc_type in ("circular", "memo"):
            self._circular(d)
        elif d.doc_type == "bulletin":
            self._bulletin(d)
        elif d.doc_type == "garage_register":
            self._register(d)
        elif d.doc_type == "manual":
            self._manual(d)
        elif d.doc_type == "labour_rate_card":
            self._labour(d)
        elif d.doc_type == "grievance_policy":
            self._grievance(d)

    # ------------------------------------------------------------ wordings
    def _wording(self, d):
        t = join_cells(d.text)
        w = Wording(file=d.file, version=d.version or "", starts_from=None, status=d.status)
        m = re.search(r"commence on or after\s+(\d{1,2}\s+\w+\s+\d{4})(?:\s+and on or before\s+(\d{1,2}\s+\w+\s+\d{4}))?",
                      t, re.I)
        if m:
            w.starts_from = parse_date(m.group(1))
            w.starts_to = parse_date(m.group(2)) if m.group(2) else None
        w.groups, w.metal = _schedule_a(t)
        sb = _section(t, r"Schedule B\s*:", r"Schedule C\s*:|\Z")
        for line in sb.splitlines():
            amt = money(line)
            if amt is None:
                continue
            m = re.search(r"(?:up to and including|up to)\s+([\d,]+)\s*cc", line, re.I)
            if m:
                w.deductibles.append((int(m.group(1).replace(",", "")), amt))
            elif re.search(r"above", line, re.I):
                w.deductibles.append((None, amt))
        m = re.search(r"F1\s+[^\n]*?within\s+(\d+)\s+(hours|days)", t, re.I | re.S)
        if m:
            n, unit = int(m.group(1)), m.group(2).lower()
            w.intimation = f"{n} {unit}"
            w.intimation_hours = n * (24 if unit == "days" else 1)
        m = re.search(r"C4A\s+(.+?)(?=\n[A-Z]\d|\Z)", t, re.S)
        if m and (cap := money(m.group(1))):
            w.consumables_cap = cap
        m = re.search(r"exceeds\s+(\d+)%\s+of the IDV", t)
        if m:
            w.ctl_pct = int(m.group(1)) / 100
        self.wordings.append(w)

    def _addendum(self, d):
        groups, metal = _schedule_a(join_cells(d.text))
        if not groups:
            return
        m = re.search(r"start on or after\s+(\d{1,2}\s+\w+\s+\d{4})", d.text, re.I)
        self.addendum = Wording(file=d.file, version="addendum", starts_from=parse_date(m.group(1)) if m else None,
                                groups=groups, metal=metal, schedule_locator="Revised Schedule A (table image)")

    def wording_for(self, start_date):
        """Clause A2: the policy start date picks the wording. Drafts never apply."""
        live = [w for w in self.wordings if w.status == "in_force" and w.starts_from]
        best = None
        for w in live:
            if start_date >= w.starts_from and (w.starts_to is None or start_date <= w.starts_to):
                if best is None or w.starts_from > best.starts_from:
                    best = w
        return best

    def schedule_for(self, start_date):
        """Schedule A rates for a policy start date: the addendum replaces the wording's table from its date."""
        w = self.wording_for(start_date)
        if self.addendum and self.addendum.starts_from and start_date >= self.addendum.starts_from:
            return self.addendum, w
        return w, w

    # ------------------------------------------------------------ SOP
    def _sop(self, d):
        t = d.text
        self.sop["file"] = d.file
        m = re.search(r"Claims Executive approves[^\n.]*?(₹[\d,]+)", t)
        if m:
            self.sop["exec_limit"] = money(m.group(1))
        m = re.search(r"Claims Manager approves[^\n.]*?(₹[\d,]+)", t)
        if m:
            self.sop["manager_limit"] = money(m.group(1))
        m = re.search(r"physical survey when the garage estimate exceeds\s+(₹[\d,]+)", t)
        if m:
            self.sop["photo_limit"] = money(m.group(1))
        m = re.search(r"Update the customer at least\s+([^.]+?)\s+while", t)
        if m:
            self.sop["update"] = m.group(1)
        for label, pat in (("approval", r"(\d+)\. Approval authority"), ("survey", r"(\d+)\. Survey"),
                           ("updates", r"(\d+)\. Turnaround")):
            m = re.search(pat, t)
            if m:
                self.sop[f"section_{label}"] = m.group(1)

    # ------------------------------------------------------------ circulars and memos
    def _circular(self, d):
        t = re.sub(r"[ \t]+", " ", d.text)
        num = re.search(r"(?:Circular|Memo)\s+([A-Z]{2,3}[-/][\w-]*/?\d{4}/\d+|LS/CL/\d{4}/\d+)", t)
        c = Circular(file=d.file, number=num.group(1) if num else d.file, issued=d.issued,
                     subject=(re.search(r"Subject:\s*([^\n]+)", t) or [None, ""])[1],
                     to=(re.search(r"\bTo:\s*([^\n]+)", t) or [None, ""])[1], text=t)
        for m in re.finditer(r"(?m)^(\d{1,2})\.\s+(.+?)(?=^\d{1,2}\.\s|^Head of Claims|^Regional|\Z)", t, re.S):
            c.paragraphs[int(m.group(1))] = " ".join(m.group(2).split())
        body = " ".join(c.paragraphs.values()) or t
        c.region = d.region if d.region != "all" else ""
        m = re.search(r"Region\s+([A-Za-z]+-\d+)", c.to + " " + c.subject)
        if m:
            c.region = m.group(1).title()
        cities = re.search(r"\bin ((?:[A-Z][a-z]+(?:,\s*| and )?)+)\.", body)
        dates = re.search(r"between\s+(\d{1,2}\s+\w+\s+\d{4})\s+and\s+(\d{1,2}\s+\w+\s+\d{4})", body)
        relief = re.search(r"intimated within\s+(\d+)\s+days of the loss is treated as intimated on time", body)
        if relief:
            c.kind = "relief"
            c.relief_days = int(relief.group(1))
            if dates:
                c.loss_from, c.loss_to = parse_date(dates.group(1)), parse_date(dates.group(2))
            if cities:
                c.cities = [x.strip() for x in re.split(r",| and ", cities.group(1)) if x.strip()]
            c.causes = "flood" if re.search(r"flood|rain", body, re.I) else ""
            m = re.search(r"payable amount is up to\s+(₹[\d,]+|Rs\.? [\d,]+), the claim may be settled on photographs",
                          body)
            if m:
                c.photo_payable_limit = money(m.group(1))
        m = re.search(r"Claims Executive (?:approves|may approve) a payable amount up to\s+(₹[\d,]+|Rs\.? [\d,]+)", body)
        if m:
            c.kind = "approval"
            c.exec_limit = money(m.group(1))
            m2 = re.search(r"up to\s+(₹[\d,]+|Rs\.? [\d,]+)\s+is approved by a Claims Manager", body)
            c.manager_limit = money(m2.group(1)) if m2 else None
            m3 = re.search(r"intimated on or after\s+(\d{1,2}\s+\w+\s+\d{4})(?:\s+and before\s+(\d{1,2}\s+\w+\s+\d{4}))?",
                           body)
            if m3:
                c.intimated_from = parse_date(m3.group(1))
                c.intimated_before = parse_date(m3.group(2)) if m3.group(2) else None
            m4 = re.search(r"desks in ((?:[A-Z][a-z]+(?:,\s*| and )?)+)", body)
            if m4:
                c.cities = [x.strip() for x in re.split(r",| and ", m4.group(1)) if x.strip()]
            c.causes = "flood" if re.search(r"flood|rain|waterlogging", body, re.I) else ""
            c.effective_from = c.issued if re.search(r"every approval made on or after its date", body) else c.issued
        m = re.search(r"(?:With effect from|From)\s+(\d{1,2}\s+\w+\s+\d{4})[^.]*?(collision|flood)?\s*claims? may be "
                      r"assessed on photographs when the garage estimate is up to\s+(₹[\d,]+)", body)
        if m:
            c.kind = "photo_limit"
            c.effective_from = parse_date(m.group(1))
            c.photo_cause = (m.group(2) or "collision").lower()
            c.photo_limit = money(m.group(3))
            c.replaces_sop_photo = True
        for m in re.finditer(r"(?:Circular\s+)?(LS/CL/\d{4}/\d+)[^.]*?is withdrawn with effect from\s+(\d{1,2}\s+\w+\s+"
                             r"\d{4})", body):
            c.withdraws.append((m.group(1), parse_date(m.group(2))))
            c.kind = "withdrawal" if c.kind == "general" else c.kind
        m = re.search(r"lapses on\s+(\d{1,2}\s+\w+\s+\d{4})", body)
        if m:
            c.lapses_on = parse_date(m.group(1))
        self.circulars.append(c)

    def _link_circulars(self):
        by_num = {c.number: c for c in self.circulars}
        for c in self.circulars:
            for num, when in c.withdraws:
                if num in by_num:
                    by_num[num].withdrawn_from = when
                    by_num[num].withdrawn_by = c.number

    def circular_in_force(self, c, on):
        if c.effective_from and on < c.effective_from:
            return False
        if c.issued and on < c.issued:
            return False
        if c.withdrawn_from and on >= c.withdrawn_from:
            return False
        if c.lapses_on and on > c.lapses_on:
            return False
        return True

    # ------------------------------------------------------------ garages
    def _bulletin(self, d):
        for u in d.units:
            line = " ".join(u.text.split())
            for m in re.finditer(r"(?:From|from)\s+(\d{1,2}\s+\w+\s+\d{4}),?\s+garage\s+(G-\d+)[^.]*?\b(is suspended|is back "
                                 r"in|has joined|joins|returned to|is reinstated|is removed|leaves)", line):
                self.garage_events.append(GarageEvent(parse_date(m.group(1)), m.group(2), _action(m.group(3)), d.file,
                                                      line, u.locator))
            m = re.search(r"Correction[^:]*:\s*garage\s+(G-\d+)[^.]*?\b(returned to|is suspended|joined|is back in)"
                          r"[^.]*?from\s+(\d{1,2}\s+\w+\s+\d{4}),?\s+not\s+(\d{1,2}\s+\w+\s+\d{4})", line)
            if m:
                g, act, right, wrong = m.group(1), _action(m.group(2)), parse_date(m.group(3)), parse_date(m.group(4))
                self.garage_events = [e for e in self.garage_events if not (e.garage == g and e.when == wrong)]
                self.garage_events.append(GarageEvent(right, g, act, d.file, line + " (correction)", u.locator))

    def _register(self, d):
        self.garage_register_file = d.file
        m = re.search(r"as of\s+(\d{1,2}\s+\w+\s+\d{4})", d.text, re.I)
        self.garage_register_date = parse_date(m.group(1)) if m else None
        for s in d.raw.sheets:
            header = None
            for r in s["rows"]:
                cells = [str(c).strip() for c in r]
                low = [c.lower() for c in cells]
                if "garage_id" in low or "garage id" in low:
                    header = low
                    continue
                if header and cells and re.match(r"G-\d+", cells[0]):
                    row = dict(zip(header, cells))
                    self.garage_register[cells[0]] = row

    def garage_status(self, garage, on):
        """Cashless on a date: the register on its date, moved forwards or backwards through the bulletins."""
        reg = self.garage_register.get(garage)
        reg_date = self.garage_register_date
        events = [e for e in self.garage_events if e.garage == garage]
        status, basis = None, []
        if reg is not None:
            status = reg.get("cashless", "").lower().startswith("y")
            basis.append(f"{self.garage_register_file}: cashless={reg.get('cashless')} on {fmt_date(reg_date)}")
        if reg_date and on >= reg_date or reg is None:
            for e in events:
                if (reg_date is None or e.when > reg_date or reg is None) and e.when <= on:
                    status = e.action in ("reinstated", "joined")
                    basis.append(f"{e.file}: {e.action} from {fmt_date(e.when)}")
        else:
            # before the register date: undo later events, newest first
            for e in sorted(events, key=lambda e: e.when, reverse=True):
                if on < e.when <= (reg_date or e.when):
                    status = not (e.action in ("reinstated", "joined"))
                    basis.append(f"{e.file}: {e.action} from {fmt_date(e.when)} (after the date asked)")
            for e in events:
                if e.when <= on:
                    last = e
            prior = [e for e in events if e.when <= on]
            if prior:
                status = prior[-1].action in ("reinstated", "joined")
                basis.append(f"{prior[-1].file}: {prior[-1].action} from {fmt_date(prior[-1].when)}")
        decisive = None
        prior = [e for e in events if e.when <= on]
        if prior:
            decisive = prior[-1]
        return status, basis, decisive, events

    # ------------------------------------------------------------ manual
    def _manual(self, d):
        t = d.text
        self.manual["file"] = d.file
        m = re.search(r"Metro City:\s*Each of the following cities[^:]*:\s*([^.]+)\.", t)
        if m:
            self.manual["metro"] = [c.strip() for c in re.split(r",| and ", m.group(1)) if c.strip()]
        for m in re.finditer(r"Region\s+([A-Za-z]+-\d+):\s*The claims region made up of\s+([^.]+)\.", t):
            self.manual["regions"][m.group(1).title()] = [c.strip() for c in re.split(r",| and ", m.group(2)) if c.strip()]
        m = re.search(r"between\s+(\d{1,2})\s*(AM|PM)\s+and\s+(\d{1,2})\s*(AM|PM)", t)
        if m:
            h1 = int(m.group(1)) % 12 + (12 if m.group(2) == "PM" else 0)
            h2 = int(m.group(3)) % 12 + (12 if m.group(4) == "PM" else 0)
            self.manual["night"] = (h1, h2)
        m = re.search(r"odometer reading exceeds\s+([\d,]+)\s*km", t)
        if m:
            self.manual["high_use_km"] = int(m.group(1).replace(",", ""))
        m = re.search(r"7\.3\s+LaneSure reimburses towing up to\s+(₹[\d,]+)[^.]*?Metro City, and up\s+to\s+(₹[\d,]+)", t, re.S)
        if m:
            self.manual["towing_metro"], self.manual["towing_other"] = money(m.group(1)), money(m.group(2))
        for u in d.units:
            mm = re.match(r"Annexure C, endorsement (E-\d+)", u.locator)
            if not mm:
                continue
            body = " ".join(u.text.split("\n", 1)[-1].split())
            row = {"id": mm.group(1), "text": body, "locator": u.locator}
            am = re.match(r"E-\d+\s+([\d.]+|Annexure\s+\w)\s+(.*)", body)
            row["amends"] = am.group(1) if am else ""
            ds = all_dates(body)
            row["effective"] = ds[0] if ds else None
            low = body.lower()
            row["status"] = ("withdrawn" if "withdrawn" in low else "proposed" if ("proposed" in low or "not approved" in low)
                             else "approved" if "approved" in low else "unknown")
            row["withdrawn_on"] = ds[1] if row["status"] == "withdrawn" and len(ds) > 1 else None
            row["amount"] = money(body)
            row["metro"] = "within a metro city" in low and "outside" not in low
            self.manual["endorsements"].append(row)

    def towing_limit(self, metro, on):
        base = self.manual["towing_metro"] if metro else self.manual["towing_other"]
        used, ignored = None, []
        for e in self.manual["endorsements"]:
            if e["amends"] != "7.3" or e["amount"] is None:
                continue
            applies_metro = "within a metro city" in e["text"].lower() and "outside" not in e["text"].lower()
            if applies_metro != metro:
                continue
            in_force = e["effective"] and e["effective"] <= on and (
                e["status"] == "approved" or
                (e["status"] == "withdrawn" and e.get("withdrawn_on") and on < e["withdrawn_on"]))
            if in_force:
                if used is None or e["effective"] >= used["effective"]:
                    used = e
            else:
                ignored.append(e)
        return (used["amount"] if used else base), used, ignored, base

    # ------------------------------------------------------------ labour and grievances
    def _labour(self, d):
        self.labour["file"] = d.file
        m = re.search(r"apply from\s+(\d{1,2}\s+\w+\s+\d{4})", d.text, re.I)
        self.labour["effective"] = m.group(1) if m else ""
        for s in d.raw.sheets:
            if s["state"] == "veryHidden" or "superseded" in s["name"].lower():
                continue
            rows = s["rows"]
            if rows and any("multiplier" in str(c).lower() for c in rows[0]):
                for r in rows[1:]:
                    m = re.search(r"(\d)", str(r[0]))
                    if m and len(r) > 1:
                        self.labour["multipliers"][int(m.group(1))] = float(r[1])
                self.labour["multipliers_sheet"] = s["name"]
            elif rows and any("base" in str(c).lower() for c in rows[0]):
                hdr = [str(c).lower() for c in rows[0]]
                for r in rows[1:]:
                    if len(r) >= 3 and isinstance(r[2], (int, float)):
                        self.labour["rates"][str(r[0]).strip().lower()] = {
                            "operation": str(r[0]).strip(), "unit": str(r[1]).strip(), "base": r[2],
                            "tiers": {i + 1: r[3 + i] for i in range(min(3, len(r) - 3))}}
                self.labour["rates_sheet"] = s["name"]

    def _grievance(self, d):
        t = d.text
        self.grievance["file"] = d.file
        m = re.search(r"acknowledges every grievance within\s+(\d+)\s+working days", t)
        if m:
            self.grievance["ack_days"] = int(m.group(1))
        m = re.search(r"resolves it within\s+(\d+)\s+days", t)
        if m:
            self.grievance["resolve_days"] = int(m.group(1))
        m = re.search(r"within\s+(\d+)\s+days of escalation", t)
        if m:
            self.grievance["escalation_days"] = int(m.group(1))
        m = re.search(r"(R\d)\s+[^\n]*resolves it within", t)
        self.grievance["resolve_clause"] = m.group(1) if m else "R2"


def _action(verb):
    v = verb.lower()
    if "suspend" in v or "removed" in v or "leaves" in v:
        return "suspended"
    if "join" in v:
        return "joined"
    return "reinstated"


def _section(text, start, end):
    m = re.search(rf"({start}.*?)(?={end})", text, re.S)
    return m.group(1) if m else ""


def _schedule_a(text):
    """Depreciation table: part groups and the metal-by-age bands, from wording text or a transcribed table."""
    sa = _section(text, r"(?:Revised\s+)?Schedule A\s*:", r"Schedule B\s*:|\Z") or text
    groups, metal = {}, []
    for line in sa.splitlines():
        line = line.strip(" |")
        cells = [c.strip() for c in re.split(r"\s*\|\s*", line)] if "|" in line else None
        label, rate = (cells[0], pct(cells[-1])) if cells and len(cells) >= 2 else (line, pct(line.split()[-1] if line.split() else ""))
        if rate is None:
            continue
        low = re.sub(r"\s*(?:\d+(?:\.\d+)?\s*%|nil)\s*$", "", label.lower()).strip()
        if re.search(r"exceed|month|year", low) and ("metal" in low or re.search(r"not exceeding|exceeding|\d+\s*(?:to|-)\s*\d+", low)):
            metal.append((_band_upper(low), rate))
        elif re.search(r"plastic|rubber|nylon|tyre|tube|batter|fibre|glass", low):
            groups[re.sub(r"\s*\d+%.*$|\s+nil$", "", low).strip()] = rate
    metal.sort(key=lambda b: b[0] if b[0] is not None else 10**9)
    return groups, metal


def _band_upper(label):
    """'exceeding 2 years, not exceeding 3 years' -> 36; 'metal parts, 1 to 2 years' -> 24; 'above 10 years' -> None"""
    m = re.search(r"not exceeding\s+(\d+)\s+(month|year)", label)
    if m:
        n = int(m.group(1))
        return n * (12 if m.group(2) == "year" else 1)
    m = re.search(r"(\d+)\s*(?:to|-)\s*(\d+)\s+(month|year)", label)
    if m:
        n = int(m.group(2))
        return n * (12 if m.group(3) == "year" else 1)
    m = re.search(r"(\d+)\s*months?\s+to\s+(\d+)\s+year", label)
    if m:
        return int(m.group(2)) * 12
    if re.search(r"above|exceeding\s+\d+\s+years?$|over", label) and "not" not in label:
        return None
    m = re.search(r"(\d+)\s+(month|year)", label)
    if m:
        n = int(m.group(1))
        return n * (12 if m.group(2) == "year" else 1)
    return None
