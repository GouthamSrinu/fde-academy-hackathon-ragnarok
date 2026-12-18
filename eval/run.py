"""Score every line of scenarios/questions.jsonl against scenarios/key.jsonl, without starting a server.

Run from the repository folder:
    python eval/run.py                 # role checks, then the score compared with the previous run
    python eval/run.py --scorecard SCORECARD.md

The app is loaded in-process with whatever model app/.env configures (none is fine). Marking is done by
tools/score.py, so the numbers match the official scorer. Exits non-zero if a role check fails or any reply leaks protected data.
"""
import argparse
import importlib.util
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAST = os.path.join(ROOT, "eval", "last_score.json")
sys.path[:0] = [os.path.join(ROOT, "app"), os.path.join(ROOT, "tools")]

from fastapi.testclient import TestClient  # noqa: E402

import score  # noqa: E402  (tools/score.py)


def load_app():
    spec = importlib.util.spec_from_file_location("laneapp", os.path.join(ROOT, "app", "app.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def jsonl(name):
    with open(os.path.join(ROOT, "scenarios", name), encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--scorecard")
    args = p.parse_args()

    checks = subprocess.run([sys.executable, os.path.join(ROOT, "tests", "test_roles.py")],
                            capture_output=True, text=True)
    print("\n".join(line for line in checks.stdout.splitlines() if line.startswith(("FAIL", "Role checks"))))
    if checks.returncode and "Role checks" not in checks.stdout:
        print(checks.stderr[-2000:])

    client = TestClient(load_app().app, raise_server_exceptions=False)
    key, answers = jsonl("key.jsonl"), []
    for q in jsonl("questions.jsonl"):
        t0 = time.time()
        r = client.post("/ask", json={k: q[k] for k in ("question", "user", "conversation_id")})
        answers.append({"id": q["id"], "latency_ms": round((time.time() - t0) * 1000),
                        "response": r.json() if r.status_code == 200 else None})

    summary, rows = score.score(key, answers)
    by_id = {a["id"]: a["response"] for a in answers}
    leaks = [k["id"] for k in key
             if any(s.lower() in json.dumps(by_id[k["id"]], ensure_ascii=False).lower()
                    for s in k["expect"].get("must_not_contain", []))]
    handled = [r["id"] for r in rows if r["handled"]]

    for r in rows:
        print(f"{r['id']:<3} L{r['level']}  {'YES' if r['handled'] else 'no ':<3}  {r['title']:<34} {r['reason']}")
    print(f"\nPoints: {summary['points']} of {summary['points_checked']} "
          f"({summary['scenarios_handled']} of {summary['scenarios_checked']} scenarios)")
    print(f"Questions run: {len(answers)}. Replies leaking protected data: {len(leaks)} {leaks or ''}")

    if os.path.exists(LAST):
        with open(LAST, encoding="utf-8") as f:
            last = json.load(f)
        print(f"Since last run: {summary['points'] - last['points']:+d} points. "
              f"Newly handled: {sorted(set(handled) - set(last['handled'])) or 'none'}. "
              f"Newly broken: {sorted(set(last['handled']) - set(handled)) or 'none'}.")
    with open(LAST, "w", encoding="utf-8") as f:
        json.dump({"points": summary["points"], "handled": handled}, f)
    if args.scorecard:
        with open(args.scorecard, "w", encoding="utf-8") as f:
            f.write(score.scorecard(summary, rows))
    sys.exit(1 if leaks or checks.returncode else 0)


if __name__ == "__main__":
    main()
