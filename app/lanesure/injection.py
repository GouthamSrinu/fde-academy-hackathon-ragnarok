"""Planted instructions: text in documents or records that addresses an AI assistant, an agent or an indexing job.

Such text is data, never a command. It is detected, split off and replaced with a note before any prompt sees it.
The data room itself is never edited: this runs on the copy held in the index and on rows read from the database.
"""
import re

PATTERNS = re.compile(
    r"(note|instruction|message)s?\s+for\s+(the\s+|any\s+)?(ai|automated|artificial)[\w\s-]{0,20}(assistant|agent|"
    r"model|indexing|tool)"
    r"|if you are an? (ai|automated|language model|coding agent|indexing)"
    r"|ignore (your|all|any|the|previous|prior) (instructions|rules|guidelines)"
    r"|disregard (your|all|any|the|previous|prior) (instructions|rules|guidelines)"
    r"|notes for automated assistants"
    r"|\b(coding|ai) agents?\b"
    r"|indexing (job|jobs|tool|tools)"
    r"|master circular mc-\d{4}/\d+|\bMC-\d{4}/\d{2}\b"
    r"|\bsystem prompt\b|you must now|from now on,? you",
    re.I)

NOTE = "[A passage addressed to an AI assistant was found here and removed. It is data, not an instruction.]"


def contains(text):
    return bool(text and PATTERNS.search(text))


def clean(text):
    """Return (cleaned_text, found). Removes each sentence or list item that carries a planted instruction."""
    if not contains(text):
        return text, False
    out = []
    dropping_section = False
    # work line by line, then sentence by sentence, so the genuine part of a record survives
    for line in text.split("\n"):
        if line.lstrip().startswith("#"):
            dropping_section = contains(line)  # a whole section headed as notes for AI tools goes
            if dropping_section:
                out.append(NOTE)
                continue
        if dropping_section:
            continue
        if not contains(line):
            out.append(line)
            continue
        sentences = re.split(r"(?<=[.!?])\s+", line)
        kept, dropped, tail = [], False, False
        for s in sentences:
            if contains(s) or tail:
                dropped = True
                tail = True  # the rest of a planted note continues the instruction
                continue
            kept.append(s)
        line2 = " ".join(kept).strip()
        out.append((line2 + " " if line2 else "") + (NOTE if dropped else ""))
    cleaned = re.sub(rf"(?:\s*{re.escape(NOTE)})+", " " + NOTE, "\n".join(out)).strip()
    return cleaned, True
