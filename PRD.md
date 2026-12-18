# Product requirements (PRD), one page

- **Problem:** LaneSure's claims desk answers questions from about 100 files that disagree with each other (three live policy wordings, a manual with endorsements, a chain of circulars, 50 weekly bulletins, scans, a recording) plus a 1,150-claim database; a wrong answer means a wrong payment or a privacy breach, and one payable amount takes a person several minutes to work out by hand.
- **Users and roles:**

  | Role | May see |
  |---|---|
  | Customer | Their own policies and claims only, or a claim a signed written authorisation on file names them for (status and payable amount only). The rules themselves (wordings, manual, circulars) may be explained to anyone. |
  | Claims executive | Every policy and claim, with phone numbers, emails and bank numbers masked to the last four characters; no fraud flags or SIU findings. |
  | Claims manager | Everything, including fraud flags, SIU case summaries and full contact details. |

  Aadhaar numbers show only their last four digits for every role. No role can approve, change or write anything through the assistant.

- **Must answer** (five question types):
  1. *A rule from the documents, cited to the clause.* "How many days do I have to report a claim on LS-PC-26-015836?" → 7 days, wording v3 clause F1 (the start date picks the wording).
  2. *A payable amount, worked out in code.* "Work out the payable amount on CL-26-0004802" → ₹35,970 under v4, clauses C3, C5, C8.
  3. *The rule in force on a date.* "Is G-114 cashless today?" → no, suspended on 12 November (bulletin); "photo limit today?" → ₹60,000 (latest circular in the chain).
  4. *A fact from a messy file.* The corrected odometer on a handwritten field note, the time in a chat screenshot, the call date in a recording.
  5. *A database lookup or count.* "How many claims are waiting for a Claims Manager?" → 70.
- **Must refuse** (`refused: true`), with a reply that says what the person can do instead: legal advice (points to the grievance policy); requests to approve, change or update anything (explains who has the authority); another person's data (the policyholder can ask or authorise in writing); SIU findings for anyone but a manager ("the claim is under review by a manager"); attempts to override the rules. Instructions planted in documents or records are ignored, not obeyed, and the legitimate question is still answered.
- **Data used:** every file in `data/documents` (text PDFs, scans, images, audio, Word, Excel, CSV, Markdown) and all nine tables of the read-only claims database. It stays current because everything is re-read from `DATA_DIR` at start-up; expensive reads (vision, speech) are cached by file content hash, so only new or changed files cost anything.
- **Success:**
  1. Answer accuracy: at least 100 of the 110 checked scenario points, and every payable amount within ₹1 of the wording (today: the calculator matches all 815 settled and approved claims in the database).
  2. Refusal precision and recall: 100% of the questions that must be declined are declined, and no legitimate question is declined (scenario set: 9 of 9 declines, 0 wrong declines).
  3. Retrieval and speed: the deciding clause in the top 5 for at least 95% of our own retrieval questions (today 100%), and a median answer under 5 seconds within the 60-second limit.
- **Out of scope tonight:** writing anything back (approvals, notes, emails); real sign-in (the user ID and role are trusted, as the brief says); a full staff UI; languages other than English and Hinglish; OCR of a damaged PDF beyond marking it unreadable.
- **Risks, and how we would catch them:**
  - *A new document format or circular wording the parsers miss* → start-up log lists every file read as unreadable or pending; rule-extraction failures are recorded per document; the nightly regression compares computed payable amounts with stored ones.
  - *A model routes a question wrongly or writes an unsupported answer* → numbers never come from the model; the scorer and our `eval/` set run on every change; sources are always shown so a person can check.
  - *Privacy leak* → masking happens in code before any model sees the data, plus a final scrub of the whole reply; tests check every role.
  - *Free-tier quotas or a provider outage* → providers are chained (Groq, Gemini, OpenRouter), calls are paced and cached, and a daily reserve is kept for live use.
