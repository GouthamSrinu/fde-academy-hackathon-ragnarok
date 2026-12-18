# Evaluation

## Scorecard

[Your points by level from SCORECARD.md, and which scenarios still fail, and why.]

Progress (`python eval/run.py`, no model key):

| Stage | Points of 110 | Replies leaking protected data |
|---|---|---|
| Starter with role reading only | 2 | 0 |
| Role-filtered access, masking, refusals | 21 | 0 |
| Payable amounts calculated in code (P5) | 42 | 0 |

## Retrieval

[How you measured retrieval, separately from the final answers. At least:
- a retrieval test set: questions from `eval/`, each with the file and clause that decide it
- the share of those questions whose deciding clause is in your top 5 results (recall at 5), and in your top 1
- the same numbers broken down by kind of source: text PDF, scan, image, audio, spreadsheet, Word
- one retrieval change you measured, such as adding embeddings, a reranker, metadata filters or cross-reference following, with the numbers before and after]

## Your own tests

[How many questions you added in `eval/`, why you chose them, and the one command that runs them.]

Role checks and the 53 scenario questions, in one command: `python eval/run.py`

## One improvement you measured

| What you changed | Points before | Points after | Kept? |
|---|---|---|---|
| | | | |

## Anything else you measured (optional)

[Answer time, cost per answer, OCR accuracy, or a RAGAS, DeepEval or promptfoo run.]
