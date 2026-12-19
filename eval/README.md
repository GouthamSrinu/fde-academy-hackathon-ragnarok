# Our own tests

Everything here runs from the repository folder. The answer files the runner writes (`*answers.jsonl`) are not committed.

| File | What it is |
|---|---|
| `retrieval_set.jsonl` | 52 retrieval questions written by us, each labelled with the file and clause that decides it, across text PDFs, Word, spreadsheets, Markdown, CSV, scans, images and the recording |
| `retrieval_eval.py` | Measures recall@1, recall@5 and MRR on that set, overall and by kind of source, for each retrieval stage (BM25, embeddings, fusion, rerank, authority prior, metadata filter). No language model is used |
| `retrieval_results.json` | The last measured results |
| `questions.jsonl`, `key.jsonl` | 35 end-to-end questions about other claims, worded differently from the kit (payable amounts on settled claims, statuses, counts, garages, towing, labour, rules, Hinglish, refusals, planted instructions, a three-turn conversation), in the scorer's format |
| `build_eval_set.py` | Builds those two files; expected answers come from the data, not from our code |
| `journey_questions.jsonl`, `journey_key.jsonl` | 47 questions that walk the customer, claims executive and claims manager journeys |
| `build_journey_set.py` | Builds those two files |

Commands:

```bash
python eval/retrieval_eval.py
python tools/runner.py --url http://127.0.0.1:8000/ask --questions eval/questions.jsonl --out eval/answers.jsonl
python tools/score.py --key eval/key.jsonl --answers eval/answers.jsonl
python tools/runner.py --url http://127.0.0.1:8000/ask --questions eval/journey_questions.jsonl --out eval/journey_answers.jsonl
python tools/score.py --key eval/journey_key.jsonl --answers eval/journey_answers.jsonl
python -m pytest tests -q          # offline unit tests, no model needed
```

Results are in [../EVALUATION.md](../EVALUATION.md).
