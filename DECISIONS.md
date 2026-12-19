# Decision log

## Decision 1: Amounts, dates and limits are computed in code from rules parsed out of the documents; the model never does arithmetic.
- **Context:** Payable amounts must be right to the rupee (the scorer allows ₹1), and they depend on the wording version picked by the policy start date, the car's age in completed months, material groups, add-on rules (Nil Depreciation covers only the first two claims in a policy year) and deductibles. Language models slip on sums, and the judges change the data.
- **Options:** (a) give the model the passages and ask for the amount; (b) hardcode the rates in Python; (c) parse Schedule A and B, F1, C4A, C7, SOP limits, circulars, endorsements and labour rates from the documents at start-up and run a clause-C8 calculator in code.
- **Chosen because:** (c) is exact and still follows the data: the calculator matches the stored payable amount on all 815 settled and approved claims in the database, and a changed rate in a judge's data room flows through without a code change. (b) would break on changed data; (a) was wrong on multi-line claims in early tests.
- **Trade-off:** Parsers for each kind of rule take time to write and can miss a document phrased in a new way; such a miss shows up as a missing rule in the start-up log rather than as a quietly wrong answer.
- **Revisit when:** the rule documents become too varied for patterns; then use a model to extract each rule into a fixed schema once per document (cached by hash), and keep the calculator in code.

## Decision 2: Chunk by legal unit and carry metadata, instead of fixed-size page chunks.
- **Context:** Many scenarios count only if one source names both the file and the deciding clause ("16_Motor_Claims_Manual_2026.pdf, section 4.6"), and the data room is full of near-duplicates (three wording versions, 50 bulletins, drafts, another insurer's papers).
- **Options:** fixed 500-token chunks; one chunk per page; one chunk per clause, section, schedule, annexure, endorsement row, circular paragraph, bulletin item, spreadsheet sheet, CSV row and transcript segment.
- **Chosen because:** a clause-level chunk is exactly what an answer must cite, and its metadata (type, version, effective and issue dates, status, region, owner, who may see it) lets SQL drop drafts, proposals, archived and other insurers' files before ranking. Each chunk also carries its heading: before this, clause N2 ("Tyres, tubes and batteries are not covered by this add-on") never mentioned "Nil Depreciation" and was missed; with it, N2 ranks first.
- **Trade-off:** Chunking needs per-format rules (PDF tables come out one cell per line and had to be re-joined; a manual's contents page looked like headings).
- **Revisit when:** a new document family arrives without numbered clauses; fall back to paragraph chunks with a heading path.

## Decision 3: One SQLite file holds the chunks, metadata, FTS5 keyword index and embeddings, rebuilt from `DATA_DIR` at start-up.
- **Context:** The judges point `DATA_DIR` at a changed folder; Cloud Run has only `/tmp` writable; free tiers only.
- **Options:** a hosted vector database; Chroma or FAISS beside the claims database; SQLite FTS5 plus embeddings in our own `index.db`.
- **Chosen because:** no extra service to run or pay for, metadata filters are plain SQL, and BM25 plus embeddings with reciprocal rank fusion gave recall@5 of 100% on our 52 retrieval questions (BM25 alone 94%). Start-up is about 30 seconds because embeddings and vision/speech reads are cached by content hash. The claims database is never touched (opened read-only, `SELECT` only).
- **Trade-off:** Brute-force similarity over ~800 vectors is fine now but would not scale to a real insurer's archive.
- **Revisit when:** the corpus passes ~100,000 chunks; then add `sqlite-vec` or a proper ANN index.

## Decision 4: When a scanned page has both a text layer and an image, read the image too, and trust the image when they disagree.
- **Context:** Circular LS/CL/2026/44 is a scan whose hidden text layer says the executive limit is ₹1,60,000 while the scanned image says ₹1,00,000. Which one you read decides scenario E1 (a ₹1,09,200 claim needs a Claims Manager, not an executive).
- **Options:** use the text layer when present (fast, free); always OCR; read the image with a vision model whenever a page carries an image, compare the numbers, and prefer the image.
- **Chosen because:** what a person sees is what governs; the comparison is logged ("the embedded text layer disagrees with the image on 160000; the image was used"). It also catches a rate table that exists only as an image (the 2027 rate card addendum).
- **Trade-off:** About nine vision calls at first start, paced by free-tier limits (about three minutes once, then cached).
- **Revisit when:** vision quotas tighten; then compare against Tesseract first and call a vision model only on disagreement.

## Decision 5: The model decides what is being asked; code decides what the person may see.
- **Context:** Keyword guards misfire both ways ("Who has the authority to *approve* claim X?" must be answered; a reworded or Hinglish request to approve must be declined). But a model can be talked into sharing a neighbour's claim.
- **Options:** keyword rules for everything; the model for everything; a split.
- **Chosen because:** one structured model call per question returns the English rewrite (Hinglish included), the intent, any refusal and the IDs; ownership, written-authorisation matching, role rules, SIU access and masking are deterministic code applied before any data reaches a model, plus a final scrub of the whole reply. The router must commit to the "refuse" intent to decline; a stray refusal note on a normal intent is ignored (this fixed a wrongly declined "LaneSure has no such rule" question).
- **Trade-off:** Every question costs at least one model call, which matters on free quotas.
- **Revisit when:** a cheap local classifier reaches the same refusal accuracy; then route without a hosted model.

## Decision 6: Pace and spread model calls across free providers instead of retrying on errors.
- **Context:** Groq's free plan allows 8,000 tokens a minute and 100 requests a day per model; one scenario run needs about 75 calls.
- **Options:** one provider with retries; a fixed delay; a pacer that tracks recent use per model, honours each 429's "try again in Xs", keeps a daily reserve, and interleaves Groq, Gemini and OpenRouter.
- **Chosen because:** zero rate-limit failures on the full scenario run after the change (one question timed out before it), and every reply is cached so re-runs are free.
- **Trade-off:** Answers can take a few seconds longer when every model is at its per-minute limit.
- **Revisit when:** a paid tier is available; then drop the pacer and keep the cache.
