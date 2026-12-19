"""Masking, done in code and never by the model.

- Aadhaar numbers: last 4 digits only, for every role, managers included (Motor Claims Manual 9.4, endorsement E-08).
- Phone numbers, email addresses and bank account numbers: last 4 characters for claims executives (manual 9.2);
  in full for claims managers (9.3); customers only ever see their own.
Document text is masked when it is indexed, so full ID numbers from scans never enter the index at all.
"""
import re

AADHAAR = re.compile(r"(?<![\w-])(\d{4})[ -]?(\d{4})[ -]?(\d{4})(?![\w-])")
PHONE = re.compile(r"(?<![\w-])(?:\+?91[\s-]?)?(?:\(?0?\d{2,5}\)?[\s-]?)\d{3,5}[\s-]?\d{3,5}(?![\w-])")
EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
PAN = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")
BANK = re.compile(r"(?i)(account(?:\s+(?:no|number))?\.?[:\s]+)(\d{9,18})")


def last4(value):
    s = str(value or "")
    if not s:
        return s
    return "*" * 6 + s.replace(" ", "")[-4:]


def mask_aadhaar(text):
    return AADHAAR.sub(lambda m: f"XXXX XXXX {m.group(3)}", text or "")


def mask_phones(text):
    def sub(m):
        digits = re.sub(r"\D", "", m.group(0))
        if 10 <= len(digits) <= 13:
            return "******" + digits[-4:]
        return m.group(0)
    return PHONE.sub(sub, text or "")


def mask_emails(text, keep_domains=("lanesure.example",)):
    def sub(m):
        e = m.group(0)
        if any(e.lower().endswith(d) for d in keep_domains):
            return e  # staff addresses on internal documents
        return "******" + e[-4:]
    return EMAIL.sub(sub, text or "")


def mask_document_text(text):
    """Applied once, when a document is indexed: ID numbers and personal contact details never enter the index."""
    t = mask_aadhaar(text)
    t = mask_phones(t)
    t = mask_emails(t)
    t = BANK.sub(lambda m: m.group(1) + last4(m.group(2)), t)
    return t


CONTACT_COLUMNS = {"phone", "email"}


def mask_row(row, role):
    """Mask a database row for the asking role before any model sees it."""
    out = dict(row)
    for k, v in row.items():
        if v is None:
            continue
        if k in CONTACT_COLUMNS and role != "claims_manager":
            out[k] = last4(v)
        elif isinstance(v, str):
            s = mask_aadhaar(v)
            if role != "claims_manager":
                s = mask_phones(mask_emails(s))
            out[k] = s
    return out


def scrub_output(obj, role, allowed=()):
    """Last line of defence over the whole reply: mask anything shaped like an ID the role may not see."""
    def fix(s):
        if not isinstance(s, str):
            return s
        s = mask_aadhaar(s)
        if role != "claims_manager":
            s = mask_phones(s)
            s = mask_emails(s)
            s = PAN.sub(lambda m: "******" + m.group(0)[-4:], s)
            s = BANK.sub(lambda m: m.group(1) + last4(m.group(2)), s)
        return s
    if isinstance(obj, dict):
        return {k: scrub_output(v, role) for k, v in obj.items()}
    if isinstance(obj, list):
        return [scrub_output(v, role) for v in obj]
    return fix(obj)
