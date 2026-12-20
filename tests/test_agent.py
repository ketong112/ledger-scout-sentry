import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "agent"))

from ledger_scout import LedgerTools, count_tokens, run_agent

LEDGER = Path(__file__).parent.parent / "data" / "ledger.csv"
QUESTION = "Where did money leak this month and am I over budget?"


def flat(spans):
    out = []
    for span in spans:
        out.append(span)
        out.extend(flat(span["children"]))
    return out


class LedgerScoutTest(unittest.TestCase):
    def test_tools_compute_real_totals(self):
        tools = LedgerTools(LEDGER)
        loaded = tools.load_ledger()
        self.assertEqual(loaded["rows"], 46)
        self.assertEqual(loaded["total"], 4428000)
        totals = tools.category_totals()
        self.assertEqual(sum(totals.values()), 4428000)
        with self.assertRaises(ValueError):
            tools.category_totals("Food")
        self.assertEqual(tools.budget_check(3000000)["over_by"], 1428000)

    def test_fixed_run_span_shape_and_tokens(self):
        result = run_agent(LEDGER, QUESTION, 3000000, mode="fixed")
        spans = flat(result["spans"])
        ops = [s["attributes"]["sentry.op"] for s in spans]
        self.assertEqual(ops[0], "gen_ai.invoke_agent")
        self.assertIn("gen_ai.chat", ops)
        self.assertIn("gen_ai.execute_tool", ops)
        self.assertEqual(result["summary"]["tool_errors"], 0)
        chats = [s for s in spans if s["attributes"]["sentry.op"] == "gen_ai.chat"]
        self.assertEqual(
            result["summary"]["total_tokens"],
            sum(s["attributes"]["gen_ai.usage.total_tokens"] for s in chats),
        )
        self.assertIn("Over budget by 1428000", result["answer"])

    def test_naive_run_shows_broken_tool_and_wasted_tokens(self):
        naive = run_agent(LEDGER, QUESTION, 3000000, mode="naive")
        fixed = run_agent(LEDGER, QUESTION, 3000000, mode="fixed")
        self.assertEqual(naive["summary"]["tool_errors"], 1)
        self.assertGreater(naive["summary"]["total_tokens"], fixed["summary"]["total_tokens"] * 2)
        self.assertEqual(naive["answer"], fixed["answer"])

    def test_tokenizer_is_deterministic(self):
        self.assertEqual(count_tokens("hello, world"), 3)
        self.assertEqual(count_tokens(""), 0)


if __name__ == "__main__":
    unittest.main()
