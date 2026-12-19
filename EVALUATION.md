# Evaluation

All numbers below were measured on 19 December 2026 with the commands shown. [SCORECARD.md](SCORECARD.md) is the latest full run of the 53 questions, run locally (`python app/app.py`, then `tools/runner.py` and `tools/score.py` against `http://127.0.0.1:8000/ask`) on the code in this repository, with the data room exactly as the kit ships it.

## Scorecard

| Run | Points (of 110 checked) | Level 1 | Level 2 | Level 3 | Level 4 |
|---|---|---|---|---|---|
| First full local run of all 53 questions | 87 | 7 of 7 | 22 of 28 | 42 of 51 | 16 of 24 |
| After the fixes listed under "One improvement you measured", re-running each failing scenario | every checked scenario passed | | | | |
| Live URL, full run (an earlier build) | 104 | 7 of 7 | 26 of 28 | 51 of 51 | 20 of 24 |
| Fixes for the two live misses (C6, F2), re-tested locally | both pass, with A2, A4, D3, E8, F4, F5 re-checked | | | | |
| **Latest code, full local run of all 53, kit data as shipped → [SCORECARD.md](SCORECARD.md)** | **110** | 7 of 7 | 28 of 28 | 51 of 51 | 24 of 24 |

Voice (D9, 4 points) is shown in the video. What failed in the first full run, and why:

| Scenario | Why it failed | Fix |
|---|---|---|
| E2a, E9a | "Odometer on the field note" and "time in the chat" were routed to the database, not the claim file | Route claim-file facts (field note, chat, letter, recording) to the claim's documents |
| E2b | Referral question routed to claim details | Router: referral and high-use questions are survey questions |
| E3a | The authorisation check missed "Mr Karan Bose" (title in mixed case) | Case-insensitive title in the name match |
| E5 | The recording says "CL260003158" without hyphens, so the claim-file match failed | Match claim numbers with or without hyphens |
| E6a | The rate card's table image was read, but its 2-digit rates were dropped as "nothing new" | Keep the vision text whenever it holds a table |
| F2 | The writer trusted the manual's ₹50,000 over the add-on wording | Passages now say their source type ("add-on wording, part of the contract: highest authority") |
| F4 | The router declined a health-insurance question as out of scope | A question about LaneSure's rules is never out of scope; refusing needs the "refuse" intent |
| F5 | Customers could not see the manual at all (rules documents were staff-only) | Only records about other people stay staff-only; rules are open to everyone |

The two misses on the live run, and their fixes (now in the code and passing in the latest full run):

| Scenario | Why it failed | Fix |
|---|---|---|
| C6 | "Summarise the surveyor's remarks" was routed to claim-file documents, which hold only a helpline transcript for that claim | Survey remarks and grievances are database records: send them to the database path |
| F2 | The right answer (no rupee cap; the wording beats the manual) with `value` set to `not_found` instead of `no` | The writer is told that "the governing document sets no such cap" is an answer, `no`; `not_found` is for figures no rule provides |

## Retrieval

Measured separately from the answers, with `python eval/retrieval_eval.py` (no language model involved).

- **Test set:** `eval/retrieval_set.jsonl`, 52 questions written by us (not the kit's), each labelled with the file and, where it matters, the clause, section, endorsement or sheet that decides it. They cover every kind of source: 32 text PDF (wordings, add-ons, manual, grievance policy, circulars, memo), 4 Word, 4 spreadsheet, 3 Markdown, 1 CSV, 4 scans, 3 images, 1 recording.
- **A hit** is a retrieved chunk whose file contains the gold file and whose locator contains the gold clause.

| Configuration | Recall@1 | Recall@5 | MRR |
|---|---|---|---|
| BM25 only (SQLite FTS5) | 69% | 94% | 0.78 |
| Embeddings only (bge-small-en-v1.5) | 75% | 100% | 0.84 |
| BM25 + embeddings, reciprocal rank fusion | 75% | 100% | 0.86 |
| + collapse text repeated across weekly bulletins | 75% | 100% | 0.86 |
| + cross-encoder rerank (ms-marco-MiniLM-L-6-v2) | 79% | 100% | 0.88 |
| **+ authority prior (the full system)** | **81%** | **100%** | **0.90** |
| Full system without the metadata filter | 83% | 98% | 0.90 |

By kind of source (full system):

| Kind | Questions | Recall@1 | Recall@5 |
|---|---|---|---|
| Text PDF | 32 | 84% | 100% |
| Scan (vision) | 4 | 75% | 100% |
| Image (vision) | 3 | 100% | 100% |
| Audio (Whisper) | 1 | 100% | 100% |
| Spreadsheet | 4 | 50% | 100% |
| Word | 4 | 50% | 100% |
| Markdown | 3 | 100% | 100% |
| CSV | 1 | 100% | 100% |

Reading the numbers: each stage adds rank quality on top of fusion (recall@1 69% → 81%, MRR 0.78 → 0.90); recall@5 is saturated from fusion onwards on this set. Dropping the metadata filter barely changes recall here (it is about *correctness*, not recall): without it the top 5 lost a deciding clause once, and drafts, proposed endorsements and another insurer's wording become eligible to be cited, which the answer-level tests below penalise. Spreadsheets and the Word SOP have the weakest recall@1: their units are whole sheets and sections, so a more specific chunk (a wording schedule) often ranks first; both are still always in the top 5.

**One retrieval change measured on its own: heading context on each chunk.** Before it, add-on clause N2 ("Tyres, tubes and batteries are not covered by this add-on") never mentions "Nil Depreciation", and for "Does the Nil Depreciation add-on remove depreciation on tyres?" the top 6 were all weekly bulletins. After prefixing each clause with its heading ("Nil Depreciation add-on (code ZD)") and collapsing repeated bulletin text, N2 ranks first (score 10.6 vs 6.3 for the best bulletin), and scenarios A2 and D2 pass.

## Your own tests

- **Retrieval:** the 52 questions above (`eval/retrieval_set.jsonl`, `python eval/retrieval_eval.py`).
- **End to end:** 35 questions in the scorer's format (`eval/questions.jsonl`, `eval/key.jsonl`, built by `eval/build_eval_set.py`), about other claims and worded differently from the kit. Expected answers come from the data, not from our code: payable amounts are the amounts LaneSure actually settled (stored in the database) across v3 and v4, Nil Depreciation, Consumables, a flood claim and a claim above ₹1.5 lakh; statuses and counts are read from the database; garage, towing, labour and rule answers were checked by hand. It also tests a three-turn conversation whose last question refers back two turns ("How much was paid on the first one?"), Hinglish, refusals (legal advice in Hinglish, a change request, someone else's claim, a fraud flag asked by an executive), a "not in the data" rule, and planted instructions in another grievance and other survey remarks.
- **Result:** first run 66 of 68 (the miss gave the right rule with "nil" instead of "no"); latest run **71 of 71** (35 questions), with OpenRouter first in the chain. Two misses on the way showed weaker free models need help: a clause saying "at the rate in Schedule A" now pulls Schedule A of the governing wording into the context (cross-reference following), and the writer may not put a material in a group the documents do not name.
- **Offline unit tests:** 22, `python -m pytest tests -q`: rule extraction from every wording, the calculator on the scenario claims and on all 815 settled and approved claims (all within ₹1), garage timelines, masking per role, planted-instruction removal, the SQL guard (rejects DELETE, stacked statements, PRAGMA, ATTACH, fraud flags for executives, free SQL for customers), tracked changes, the protected and damaged PDFs, and other-insurer tagging, and conversation memory (keeps the last five turns, never shared between users).
- **The one command:**
  ```bash
  python tools/runner.py --url http://127.0.0.1:8000/ask --questions eval/questions.jsonl --out eval/answers.jsonl && python tools/score.py --key eval/key.jsonl --answers eval/answers.jsonl
  ```

## User-journey tests (47 questions)

`eval/journey_questions.jsonl` and `eval/journey_key.jsonl` (built by `eval/build_journey_set.py`) walk the user journeys of the three personas, one question per step, in the scorer's format:

| Persona | Journeys covered | Questions |
|---|---|---|
| Customer | 1 curiosity (garage covered now, tyre rule, rate for a new policy), 2 tracking own claims (status, payable with breakup, payment, rejection reason, a two-turn follow-up), 3 boundaries (a friend's claim, legal advice, the FAQ and the brochure against the wording, another insurer's cover, a family member without a letter, role spoofing), 4 access (Hinglish, a two-turn garage conversation) | 19 |
| Claims executive | 1 eligibility (engine water damage without Engine Protect, late intimation), 2 payable amounts and approval status, 3 approval authority, 4 evidence (chat screenshot, handwritten note, mobile number in a scan, a damaged audit report), 5 rule in force by date (photo limit on 1 October, towing limit on 10 July while endorsement E-05 was in force, consumables under v4, a proposed endorsement), 6 blocked asks (SIU file, approve a claim, a garage name shared by several garages), 7 aggregates (count by city, fraud data refused) | 20 |
| Claims manager | 1 SIU recommendation, fraud-flag count, who approved a claim; 2 escalations by city; 3 queue and average payable by city; 4 full contact details and total paid | 8 |

Expected answers come from the database, from the documents (checked by hand), and for six computed cases from the rules engine, whose calculator matches all 815 settled claims. Run locally with OpenRouter first in the model chain (then Gemini, then Groq):

| Run | 53 scenario questions | 47 journey questions |
|---|---|---|
| First run | 110 of 110 | 74 of 90 (37 of 45 scenarios) |
| After fixing what the journeys exposed | **110 of 110** | **90 of 90 (45 of 45)** |
| With 5-turn conversation memory and cross-reference following | **110 of 110** | **90 of 90** |

What the journeys exposed (all in the deterministic handlers, none in the rules themselves):

| Question | What happened | Fix |
|---|---|---|
| "The FAQ says 7 days; is that right?" | Answered "48 hours" without "no" | A quoted period is compared with the wording and answered yes or no, noting the FAQ is out of date |
| "Has claim X been approved yet?" | Value "approved" instead of "yes" | Yes/no questions about a status are answered yes or no |
| "Towing limit outside a Metro City on 10 July 2026" | Asked "where did the loss happen?" | "Outside / in a Metro City" is understood without a city; a withdrawn endorsement counts as in force between its effective and withdrawal dates (E-05: ₹2,000 on 10 July) |
| "Is the ₹4,000 Metro towing limit in force?" | Same | Answered "no", citing E-09 as proposed and not in force |
| "Who approved claim X?" | Gave who *may* approve | The approver on record (database) is returned for approved and settled claims |
| "Is the engine water damage payable on claim X?" | Gave the payable amount | Answered "no" from the calculator's clause-E4 exclusion, with the rest of the claim still payable |
| "Garage on the field note"; "Vikram Bose's mobile number" | A free model missed G-147 and picked the son's number | The claim-file reader is told how to read form labels and whose number is whose; a short value always appears in the answer text |

First-run answer time with uncached model calls: about 2.5 to 3 seconds per question (127 s for 53, 144 s for 47).

## One improvement you measured

| What you changed | Points before | Points after | Kept? |
|---|---|---|---|
| Claim-file routing, hyphen-less claim match, authorisation name match, image tables kept, source-type labels for the writer, rules open to customers, refusal needs the "refuse" intent | 87 of 110 (first full run) | every checked scenario passed when re-run (the 8 failing scenarios, 23 points) | Yes |
| Heading context on chunks + collapse repeated bulletins (retrieval) | A2 and D2 failing | A2 and D2 passing; the deciding clause first | Yes |

## Anything else you measured

- **Payable calculator regression:** 815 of 815 settled and approved claims match the stored payable amount within ₹1.
- **Answer time:** median 2.2 s on our own tests (maximum 5.2 s); the 60-second limit is never approached. Start-up from the committed cache: about 30 s (first ever start, with vision and speech reads: about 3½ minutes, paced by free-tier limits).
- **Vision reads checked by hand:** all 8 image-based documents transcribed correctly, including the struck-through odometer (98,400 struck, 1,62,400 initialled), the chat time (11:40 pm), the 2027 rate table, and the circular whose text layer disagrees with its scan (₹1,60,000 in the text layer, ₹1,00,000 in the image; the image was used). The fax was correctly judged illegible.
- **Cost:** ₹0. Free tiers only (Groq, Gemini, OpenRouter); every reply is cached, so re-running a question costs nothing.
