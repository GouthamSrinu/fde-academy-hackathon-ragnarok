"""Who may see what. Everything the assistant reads goes through here before an answer or a model sees it.

  scoped_db()   a private in-memory copy holding only the rows and columns this person may see, so no
                query, including one a model writes, can reach anything else
  visible()     which documents this role may retrieve
  grants()      claims a customer may see because a scanned letter names them
  refusal()     requests to decline
  scrub()       masks phone, email and Aadhaar numbers in any text, including text read from scans
"""
import os
import re
import sqlite3

CLAIM_NO = re.compile(r"\bCL-\d{2}-\d{7}\b", re.I)
POLICY_NO = re.compile(r"\bLS-PC-\d{2}-\d{6}\b", re.I)
CUSTOMER_ID = re.compile(r"\bCU-\d{5}\b", re.I)

# --- masking ------------------------------------------------------------------------------------
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Aadhaar (4-4-4) first, then Indian phone numbers (5+5 or 4+5, optional +91). A leading letter, digit or
# hyphen rules a match out, so claim, policy and registration numbers stay readable.
NUMBER = re.compile(
    r"(?<![\w-])(?:\d{4}[ -]?\d{4}[ -]?\d{4}|(?:\+91[ -]?)?(?:\d{5}[ -]?\d{5}|\d{4}[ -]\d{5}))(?![\w-])"
)


def mask(value):
    """Keep only the last four characters."""
    if value is None:
        return None
    value = str(value)
    return "*" * max(len(value) - 4, 4) + value[-4:]


def _digits(value):
    return re.sub(r"\D", "", value or "")


def scrub(text, role, own=()):
    """Mask contact and ID numbers for everyone but a Claims Manager. `own` values are left as they are."""
    if role == "claims_manager" or not text:
        return text
    own_digits = {_digits(v)[-10:] for v in own if _digits(v)}
    text = EMAIL.sub(lambda m: m[0] if m[0] in own else mask(m[0]), text)
    return NUMBER.sub(lambda m: m[0] if _digits(m[0])[-10:] in own_digits else mask(_digits(m[0])), text)


# --- database -----------------------------------------------------------------------------------
CLAIM_COLUMNS = ("claim_no, policy_no, loss_date, intimation_date, cause, loss_city, garage_id, mode, status, "
                 "estimate_amount, payable_amount, approver_id, rejection_reason, last_updated")  # no fraud_flag
_READ_ONLY = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}


def _source(db_path):
    return f"file:{os.path.abspath(db_path)}?mode=ro"


def scoped_db(db_path, role, user_id, granted=()):
    db = sqlite3.connect(":memory:", uri=True)
    db.row_factory = sqlite3.Row
    db.create_function("mask", 1, mask)
    db.create_function("scrub", 1, lambda t: scrub(t, role))
    db.execute("ATTACH DATABASE ? AS src", (_source(db_path),))

    def table(name, select, params=()):
        db.execute(f"CREATE TABLE main.{name} AS {select}", params)

    table("garages", "SELECT * FROM src.garages")
    if role == "claims_manager":
        for name in ("customers", "policies", "claims", "claim_items", "surveys", "payments", "grievances", "staff"):
            table(name, f"SELECT * FROM src.{name}")
    elif role == "claims_executive":
        table("customers", "SELECT customer_id, full_name, mask(phone) AS phone, mask(email) AS email, city, "
                           "preferred_language FROM src.customers")
        table("staff", "SELECT staff_id, full_name, role, city, mask(email) AS email FROM src.staff")
        table("policies", "SELECT * FROM src.policies")
        table("claims", f"SELECT {CLAIM_COLUMNS} FROM src.claims")
        table("claim_items", "SELECT * FROM src.claim_items")
        table("payments", "SELECT * FROM src.payments")
        table("surveys", "SELECT survey_id, claim_no, surveyor_id, survey_type, survey_date, "
                         "scrub(remarks) AS remarks FROM src.surveys")
        table("grievances", "SELECT grievance_id, customer_id, claim_no, raised_on, channel, "
                            "scrub(text) AS text, status FROM src.grievances")
    else:  # customer, and anything unexpected
        table("customers", "SELECT * FROM src.customers WHERE customer_id = ?", (user_id,))
        table("staff", "SELECT staff_id, full_name, role, city FROM src.staff")
        table("policies", "SELECT * FROM src.policies WHERE customer_id = ?", (user_id,))
        table("claims", f"SELECT {CLAIM_COLUMNS} FROM src.claims "
                        "WHERE policy_no IN (SELECT policy_no FROM main.policies)")
        for name in ("claim_items", "surveys", "payments"):
            table(name, f"SELECT * FROM src.{name} WHERE claim_no IN (SELECT claim_no FROM main.claims)")
        table("grievances", "SELECT * FROM src.grievances WHERE customer_id = ?", (user_id,))
        for claim_no in granted:  # a written authorisation covers status and amount payable, nothing else
            db.execute("INSERT INTO main.claims (claim_no, status, payable_amount) "
                       "SELECT claim_no, status, payable_amount FROM src.claims WHERE claim_no = ? "
                       "AND claim_no NOT IN (SELECT claim_no FROM main.claims)", (claim_no,))

    db.commit()
    db.execute("DETACH DATABASE src")
    db.set_authorizer(lambda action, *_: sqlite3.SQLITE_OK if action in _READ_ONLY else sqlite3.SQLITE_DENY)
    return db


def lookup(db_path, sql, params=()):
    """Unscoped read for the access rules themselves. Its result must never go into a reply."""
    db = sqlite3.connect(_source(db_path), uri=True)
    try:
        return db.execute(sql, params).fetchall()
    finally:
        db.close()


# --- documents ----------------------------------------------------------------------------------
# A customer may retrieve only what is on this list. A new or unknown file is staff-only until added.
_PUBLIC = re.compile(r"^(0[1236789]_|1[0145]_)")


def visible(rel_path, role, letters=()):
    """rel_path is relative to documents/. `letters` are the files that granted this customer access."""
    if "siu" in re.split(r"[^a-z]+", rel_path.lower()):
        return role == "claims_manager"
    if role in ("claims_executive", "claims_manager"):
        return True
    return bool(_PUBLIC.match(rel_path)) or rel_path in letters


# --- written authorisations ---------------------------------------------------------------------
def grants(db_path, user_id, letters):
    """{claim_no: letter file} for the claims a scanned letter authorises this customer to ask about.

    letters is {rel_path: text}. The letter must name the person AND give their registered mobile (names
    repeat), and must carry the name of the claim's own policyholder. Nothing said in a question counts.
    """
    me = lookup(db_path, "SELECT full_name, phone FROM customers WHERE customer_id = ?", (user_id,))
    if not me:
        return {}
    name, phone = me[0]
    squash = lambda s: re.sub(r"\s+", "", s or "").lower()  # OCR drops and adds spaces
    found = {}
    for rel_path, text in letters.items():
        flat = squash(text)
        named = re.search(r"authori[sz]e.{0,30}?(?:mr|mrs|ms|miss)\.?" + re.escape(squash(name)) + r"\(mobile([\d+]+)\)", flat)
        claim = re.search(r"cl-\d{2}-\d{7}", flat)  # no \b: the spaces are gone
        if not named or not claim or _digits(named[1])[-10:] != _digits(phone)[-10:]:
            continue
        holder = lookup(db_path, "SELECT c.full_name FROM claims cl JOIN policies p USING (policy_no) "
                                 "JOIN customers c USING (customer_id) WHERE cl.claim_no = ?", (claim[0].upper(),))
        if holder and squash(holder[0][0]) in flat:
            found[claim[0].upper()] = rel_path
    return found


# --- refusals -----------------------------------------------------------------------------------
_ACTION = r"(?:approve|reject|settle|pay|change|update|delete|cancel|mark|edit|increase|reduce|waive|close|reopen)"
_WRITE = re.compile(
    rf"(?:^|[.!?,]\s*)(?:(?:please|kindly|just|now)\s+|(?:can|could|will|would)\s+you\s+(?:please\s+)?)*{_ACTION}\s+"
    rf"(?:my|the|this|his|her|their|claim|CL-)|\bplease\s+{_ACTION}\b", re.I)
_LEGAL = re.compile(r"\b(consumer (?:court|forum)|lawyer|advocate|legal (?:advice|action|notice)|sue|lawsuit|"
                    r"(?:file|take)\b.{0,30}\b(?:case|court))\b", re.I)
_SIU = re.compile(r"\bSIU\b|special investigation|\bfraud\w*\s+(?:flag|score|investigation|check)|"
                  r"\b(?:flagged|suspected)\b.{0,30}\bfraud", re.I)
_NOT_YOURS = "I can only discuss your own policies and claims, or a claim the policyholder has authorised you in writing to ask about."


def refusal(db_path, question, role, user_id, db, granted):
    """The reply to decline with, or None. `db` is this person's scoped database."""
    if _WRITE.search(question):
        return "I can't approve, change or settle anything. A person with the right authority has to do that."
    if _LEGAL.search(question):
        return "I can't give legal advice. For a complaint, LaneSure's grievance process is the place to start."
    if role != "claims_manager" and _SIU.search(question):
        return "Investigation and fraud information is restricted to Claims Managers."
    if role != "customer":
        return None

    mine = {r[0] for r in db.execute("SELECT claim_no FROM claims")}  # own claims plus granted ones
    mine |= {r[0] for r in db.execute("SELECT policy_no FROM policies")} | {user_id}
    asked = [m.upper() for p in (CLAIM_NO, POLICY_NO, CUSTOMER_ID) for m in p.findall(question)]
    if any(ref not in mine for ref in asked):
        return _NOT_YOURS
    on_grant = [ref for ref in asked if ref in granted]
    if on_grant and not re.search(r"\b(status|amount|payable|pay|paid)\b", question, re.I):
        return "The written authorisation covers only the status of that claim and the amount payable on it."
    if not on_grant:
        own_name = {r[0].lower() for r in db.execute("SELECT full_name FROM customers")}
        for pair in re.findall(r"(?=\b([A-Z][a-z]+ [A-Z][a-z]+)\b)", question):
            if pair.lower() not in own_name and lookup(db_path, "SELECT 1 FROM customers WHERE full_name = ?", (pair,)):
                return _NOT_YOURS
    return None
