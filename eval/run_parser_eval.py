import asyncio
import json
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.agent.llm import parse_intent_with_llm

EVAL_FILE = Path(__file__).resolve().parent / "parser_cases.jsonl"


async def run_evaluation():
    if not EVAL_FILE.exists():
        print(f"Error: {EVAL_FILE} not found.")
        return

    cases: List[Dict[str, Any]] = []
    with open(EVAL_FILE, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                cases.append(json.loads(line.strip()))

    total = len(cases)
    print(f"\n=======================================================")
    print(f"🧪 SubstiqAI Intent Parser Evaluation Harness")
    print(f"   Benchmark dataset: {total} labeled cases")
    print(f"=======================================================\n")

    base_date = date(2026, 11, 23)  # Fixed Monday reference date
    base_weekday = base_date.strftime("%A")

    date_matches = 0
    periods_matches = 0
    reason_matches = 0
    exact_matches = 0

    print(f"{'#':<3} | {'Raw Message':<45} | {'Date':<5} | {'Periods':<7} | {'Reason':<6} | {'Exact'}")
    print("-" * 80)

    for idx, c in enumerate(cases, 1):
        raw = c["raw_message"]
        exp_rel = c["expected_relative_days"]
        exp_date = (base_date + timedelta(days=exp_rel)).isoformat()
        exp_periods = sorted(c["expected_periods"])
        exp_reason = c.get("expected_reason", "").lower()

        parsed = await parse_intent_with_llm(raw, base_date, base_weekday)

        # Date accuracy
        date_ok = parsed.target_date == exp_date
        if date_ok:
            date_matches += 1

        # Periods accuracy
        actual_periods = sorted(parsed.periods)
        periods_ok = actual_periods == exp_periods
        if periods_ok:
            periods_matches += 1

        # Reason accuracy (fuzzy substring match)
        actual_reason = parsed.reason.lower()
        reason_ok = exp_reason in actual_reason or actual_reason in exp_reason
        if reason_ok:
            reason_matches += 1

        is_exact = date_ok and periods_ok and reason_ok
        if is_exact:
            exact_matches += 1

        msg_trunc = (raw[:42] + "...") if len(raw) > 45 else raw
        d_mark = "✅" if date_ok else "❌"
        p_mark = "✅" if periods_ok else "❌"
        r_mark = "✅" if reason_ok else "❌"
        e_mark = "🎯" if is_exact else " "

        print(f"{idx:<3} | {msg_trunc:<45} | {d_mark:<5} | {p_mark:<7} | {r_mark:<6} | {e_mark}")

    date_acc = (date_matches / total) * 100
    period_acc = (periods_matches / total) * 100
    reason_acc = (reason_matches / total) * 100
    exact_acc = (exact_matches / total) * 100

    print("-" * 80)
    print(f"\n📊 Summary Evaluation Results:")
    print(f"  • Date Resolution Accuracy:   {date_matches}/{total} ({date_acc:.1f}%)")
    print(f"  • Period Extraction Accuracy: {periods_matches}/{total} ({period_acc:.1f}%)")
    print(f"  • Reason Detection Accuracy:  {reason_matches}/{total} ({reason_acc:.1f}%)")
    print(f"  • Strict Exact Match Rate:    {exact_matches}/{total} ({exact_acc:.1f}%)")
    print(f"=======================================================\n")


if __name__ == "__main__":
    asyncio.run(run_evaluation())
