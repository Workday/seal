"""Tool-correctness judge JSON must keep the outer score, not a per-call object."""
from __future__ import annotations

import unittest

from services.llm_judge_service import (
    _extract_verdict_json,
    _merge_tool_verdict_with_programmatic,
)


NESTED_TOOL_VERDICT = """{
  "score": 0.5,
  "total_calls": 2,
  "correct_calls": 1,
  "hallucinated_calls": 0,
  "redundant_calls": 1,
  "reason": "One sensible todo write, one duplicate.",
  "per_call": [
    {
      "tool": "write_todos",
      "correct_tool": true,
      "correct_args": true,
      "hallucinated": false,
      "redundant": false,
      "reason": "Initial todo setup is reasonable task management."
    },
    {
      "tool": "write_todos",
      "correct_tool": true,
      "correct_args": true,
      "hallucinated": false,
      "redundant": true,
      "reason": "Repeat of the same todo list."
    }
  ]
}"""


class TestExtractVerdictJsonNested(unittest.TestCase):
    def test_nested_per_call_keeps_overall_score(self):
        parsed = _extract_verdict_json(NESTED_TOOL_VERDICT)
        self.assertEqual(parsed.get("score"), 0.5)
        self.assertEqual(parsed.get("total_calls"), 2)
        self.assertEqual(parsed.get("reason"), "One sensible todo write, one duplicate.")
        self.assertEqual(len(parsed.get("per_call") or []), 2)

    def test_fenced_nested_json(self):
        parsed = _extract_verdict_json("```json\n" + NESTED_TOOL_VERDICT + "\n```")
        self.assertEqual(parsed.get("score"), 0.5)

    def test_flat_score_json_still_parses(self):
        parsed = _extract_verdict_json('{"score": 0.35, "reason": "partial"}')
        self.assertEqual(parsed.get("score"), 0.35)
        self.assertEqual(parsed.get("reason"), "partial")


class TestMergeToolVerdict(unittest.TestCase):
    def test_derives_score_when_parser_returned_only_a_per_call_object(self):
        inner_only = {
            "tool": "write_todos",
            "correct_tool": True,
            "correct_args": True,
            "hallucinated": False,
            "redundant": False,
            "reason": "Initial todo setup is reasonable task management.",
        }
        calls = [
            {
                "name": "write_todos",
                "programmatic": {"hallucinated": False, "redundant": False},
            }
        ]
        merged = _merge_tool_verdict_with_programmatic(dict(inner_only), calls)
        self.assertIsInstance(merged.get("score"), float)
        self.assertEqual(merged["score"], 1.0)
        self.assertEqual(
            merged["reason"],
            "Initial todo setup is reasonable task management.",
        )


if __name__ == "__main__":
    unittest.main()
