#!/usr/bin/env python3
"""Manual integration test for EvaluationService._get_response_gtm_companion_dev.

Usage (from repo root):
    python scripts/test_gtm_companion_dev.py "What is GTM?"
    python scripts/test_gtm_companion_dev.py --user you@example.com "Your question"
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from services.evaluation_service import EvaluationService  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Test GTM Companion dev target via evaluation_service"
    )
    parser.add_argument(
        "question",
        nargs="*",
        help="Question to send to GTM Companion (prompted if omitted)",
    )
    parser.add_argument(
        "--user",
        default="api-client@example.com",
        help="User email passed to the GTM app (default: api-client@example.com)",
    )
    args = parser.parse_args()

    question = " ".join(args.question).strip()
    if not question:
        question = input("Enter your question: ").strip()

    if not question:
        print("No question provided.", file=sys.stderr)
        return 1

    print(f"User: {args.user}")
    print(f"Question: {question}\n")
    print("Calling _get_response_gtm_companion_dev...\n")

    service = EvaluationService()
    answer = service._get_response_gtm_companion_dev(question, args.user)

    print("=" * 40 + " RESPONSE " + "=" * 40)
    print(answer)
    print("=" * 88)

    if answer.startswith("error occured,"):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
