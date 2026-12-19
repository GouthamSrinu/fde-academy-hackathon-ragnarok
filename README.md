# LaneSure claims desk assistant

**Built at FDE Academy Hackathon RAGnarök** · FDE Academy Founding Summit, Goa · 18 to 19 December 2026 · Hiring partner: Algoleap

An AI assistant for LaneSure's motor claims desk: customers and staff ask in plain words (English or Hinglish, typed or spoken), and it answers from LaneSure's messy data room and claims database, names the clause that decides each answer, works out amounts in code, and declines what it must.

| | |
|---|---|
| Live assistant | [https://lanesure-claims-638501167279.asia-south1.run.app/ask](https://lanesure-claims-638501167279.asia-south1.run.app/ask) · try it at [https://lanesure-claims-638501167279.asia-south1.run.app/docs](https://lanesure-claims-638501167279.asia-south1.run.app/docs) · chat and voice at [https://lanesure-claims-638501167279.asia-south1.run.app/](https://lanesure-claims-638501167279.asia-south1.run.app/) |
| Scorecard | [SCORECARD.md](SCORECARD.md): 104 of 110 checked on the live URL, plus voice (D9) in the video · 110 of 110 locally with the latest code |
| Video walkthrough | [link, 8 to 10 minutes] |
| Team | [name and GitHub handle for each person] |

## What it does

- **Works out what LaneSure pays, exactly.** "Work out the payable amount on claim CL-26-0004802" gives ₹35,970 under wording version 4, clause by clause. The calculator matches the stored payable amount on all 815 approved and settled claims in the database.
- **Finds the rule in force, not just a matching paragraph.** "Up to what estimate can a collision claim be assessed on photographs today?" follows the chain of circulars (33 raised it, 36 withdrew it, 43 set ₹60,000) and cites the one in force.
- **Reads what a real client hands over.** A scanned circular whose hidden text layer says ₹1,60,000 while the scan says ₹1,00,000 (the image wins), a handwritten field note with a struck-through odometer, a chat screenshot, a recorded call, a password-protected file, formulas in hidden sheets, a Word file with tracked changes, and an unreadable fax it refuses to guess at.

## How it works

```mermaid
flowchart LR
    U([Customer / executive / manager]) -->|text or voice| A["POST /ask<br/>POST /transcribe"]
    A --> R["Router<br/>one LLM call: English rewrite,<br/>intent, refusal, IDs"]
    R --> G{"Guard (code)<br/>ownership, written authorisation,<br/>role, SIU"}
    G -->|decline| X[refused: true]
    G --> H["Rules engine (code)<br/>payable, authority, intimation,<br/>survey, garages, labour, towing"]
    G --> Q[("Claims DB<br/>read-only, SELECT only,<br/>role-masked")]
    G --> S["Hybrid retrieval<br/>metadata filter → BM25 + embeddings<br/>→ RRF → rerank + authority prior"]
    S --> I[("index.db<br/>clause-level chunks + metadata")]
    D[("data/documents<br/>PDF, scans, images, audio,<br/>Word, Excel, CSV, Markdown")] -->|ingest at start-up,<br/>cached by file hash| I
    D -->|rates, limits, circulars,<br/>bulletins, endorsements| K[Knowledge] --> H
    H --> W["Answer + value + sources"]
    Q --> W
    S --> Wr["Writer LLM<br/>from quoted passages"] --> W
    W --> O["Output check<br/>mask IDs, strip planted text"] --> A
```

- **Ingestion** (`app/lanesure/readers.py`, `ingest.py`): every file under `DATA_DIR/documents` is read by content type. Pages with images go to a vision model (Groq Qwen, Gemini when its key is set, Tesseract as a fallback); the recording goes to Groq Whisper; Word tracked changes are resolved from the XML (insertions are proposals); spreadsheets keep hidden sheets and formulas are recalculated; CSV encodings are detected; a protected PDF is opened with a password found in the data room (and the password is redacted); a damaged or mostly illegible file is marked unreadable. Expensive results are cached by file hash in `cache/`, so a changed `DATA_DIR` only re-reads new files.
- **Chunks and metadata** (`documents.py`): documents are classified from their own title lines and cut by legal unit (clause, section, schedule, annexure, endorsement, paragraph, row, transcript segment), each tagged with type, version, issue and effective dates, status (in force, draft, proposed, archived, superseded, unreadable), region, owner (LaneSure or another insurer) and who may see it. Each chunk carries its heading. ID numbers are masked and planted instructions removed before indexing.
- **Retrieval** (`index.py`): SQL metadata filter first, then SQLite FTS5 BM25 and BGE-small embeddings merged by reciprocal rank fusion, repeated bulletin text collapsed, a cross-encoder rerank and an authority prior (the wording outranks the manual, bulletins and the FAQ).
- **Rules engine** (`knowledge.py`, `rules.py`): Schedule A and B rates, F1 limits, the C4A cap, SOP limits, circulars, bulletins, endorsements, labour rates and grievance timelines are parsed from the documents at start-up; nothing is hardcoded. Amounts are computed in code following clause C8.
- **Safety** (`pipeline.py`, `masking.py`, `injection.py`, `db.py`): the model decides what is being asked; code decides what the person may see. Customers see only their own records (or a claim a signed authorisation names them for); executives see contact details masked to the last four characters and no SIU findings; Aadhaar shows only its last four digits for everyone. The database is opened read-only and model-drafted SQL passes a `sqlglot` guard. Text in documents or records that addresses an AI is data, never an instruction.
- **Conversation memory** (`pipeline.py`): the last five turns of each conversation (question, short answer, claim, policy and garage) are given to the router so follow-ups resolve; memory is keyed by conversation and user, never shared between users, kept in memory for an hour, and never returned.
- **Free-tier pacing** (`llm.py`): calls spread across Groq models by recent use, honour 429 cool-downs, keep a daily reserve for the live demo, and every reply is cached.

## Run it on your laptop

```bash
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install -r app/requirements.txt
cp app/.env.example app/.env                        # paste GROQ_API_KEY (and GEMINI_API_KEY if you have one)
python app/app.py                                   # http://127.0.0.1:8000/ask, /docs, / (chat and voice)
```

Tests (offline, no model needed): `python -m pytest tests -q`

## Results

| Test | Result |
|---|---|
| RAGnarök scenarios, from [SCORECARD.md](SCORECARD.md) (latest code, run locally, kit data as shipped) | 110 of 110 checked, plus voice (D9, in the video) |
| RAGnarök scenarios on the live URL (an earlier build) | 104 of 110; the two misses (C6, F2) are fixed in the latest code |
| Offline unit tests in `tests/` | 22 passed |
| Our own tests in `eval/` | 71 of 71 points end to end (35 questions); 90 of 90 on 47 user-journey questions; retrieval recall@5 100%, recall@1 81% (52 questions) |

The details are in [EVALUATION.md](EVALUATION.md), the product brief in [PRD.md](PRD.md) and the key decisions in [DECISIONS.md](DECISIONS.md). Our own test sets and their commands are described in [eval/README.md](eval/README.md).

## Screenshots

| | |
|---|---|
| ![Executive: towing limit with the endorsement in force](screenshots/01_executive_towing_with_endorsement.jpg) | ![Customer: Hinglish question and a declined request for legal advice](screenshots/02_customer_hinglish_and_refusal.jpg) |
| A claims executive asks about towing in Pune; the answer cites endorsement E-07 and notes the withdrawn E-05 | A customer asks in Hinglish (50%, add-on clause N2), then asks for legal advice and is declined |
| ![Executive: masked contact details and an ignored planted instruction](screenshots/03_executive_masking_and_planted_instruction.jpg) | |
| Contact details masked for an executive; survey remarks summarised while a planted instruction is ignored | |

## Built with

Python, FastAPI, PyMuPDF, pypdf, pikepdf, python-docx, openpyxl, sqlglot, SQLite FTS5, sentence-transformers (BAAI/bge-small-en-v1.5, cross-encoder/ms-marco-MiniLM-L-6-v2), Groq (gpt-oss-120b, gpt-oss-20b, Qwen 3.8 27B for vision, Whisper large v3), Google Gemini (flash-lite, for vision, speech-to-text fallback and answers), OpenRouter free models (Gemma 4, GLM 5.3, Nemotron) as a further fallback, Google Cloud Run, and Claude Code as the AI coding assistant.

Keys live only in `app/.env` (git-ignored) or in Cloud Run environment variables; none are in the code, the image or the browser.

---

*LaneSure General Insurance is a fictional company. Every name, number and record in this repository is synthetic.*
