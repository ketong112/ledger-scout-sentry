"""Run naive and fixed modes, write trace evidence and a summary."""

import json
import os
from pathlib import Path

from ledger_scout import run_agent

ROOT = Path(__file__).parent.parent
QUESTION = "Where did money leak this month and am I over budget?"


def main() -> None:
    evidence = ROOT / "evidence"
    evidence.mkdir(exist_ok=True)
    results = {}
    for mode in ("naive", "fixed"):
        result = run_agent(
            ledger_path=ROOT / "data" / "ledger.csv",
            question=QUESTION,
            budget=3000000,
            mode=mode,
            dsn=os.environ.get("SENTRY_DSN"),
            conversation_id=f"ledger-scout-{mode}-demo",
        )
        results[mode] = result
        (evidence / f"trace-{mode}.json").write_text(
            json.dumps(result, indent=2), encoding="utf-8"
        )
        print(mode, json.dumps(result["summary"]))

    naive = results["naive"]["summary"]
    fixed = results["fixed"]["summary"]
    saved = naive["total_tokens"] - fixed["total_tokens"]
    pct = round(saved / naive["total_tokens"] * 100, 1)
    summary = {
        "question": QUESTION,
        "answer": results["fixed"]["answer"],
        "naive": naive,
        "fixed": fixed,
        "tokens_saved": saved,
        "tokens_saved_percent": pct,
        "note": (
            "Local evidence only. Sentry screenshots still require a real "
            "SENTRY_DSN run in the approved Sentry account."
        ),
    }
    (evidence / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
