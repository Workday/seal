"""User-triggered judge across two or more selected evaluation runs.

Unlike answer_comparison_service (ground truth vs RAG response inside one
run), this judges several runs against each other: for each question, which
run's answer reads best. Nothing is written back to Mongo -- the
compare-runs table itself is already session-local, so this is too.
"""

from __future__ import annotations

import json
import re
from typing import Callable, Dict, List, Optional

from bson import ObjectId

from services.answer_comparison_service import ANSWER_JUDGE_MODEL, _response_text, plain_text


class RunJudgeError(ValueError):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def _question_key(row: dict):
    number = (row or {}).get("question_number")
    if number is not None:
        return ("n", number)
    return ("q", (row or {}).get("question") or "")


_TAG_RE = re.compile(r"<[^>]+>")


def judge_prompt_multi(question: str, answers: List[tuple]) -> str:
    listing = "\n\n".join(f'Answer "{label}":\n{text}' for label, text in answers)
    labels = ", ".join(f'"{label}"' for label, _ in answers)
    return (
        "You compare several answers to the same question and decide which one is best.\n\n"
        f"Question:\n{question}\n\n"
        f"{listing}\n\n"
        "Choose the single best answer. Reply with JSON only, no markdown:\n"
        f'{{"winner": one of [{labels}], "reason": "one or two sentences"}}\n'
    )


def _normalize_winner(value, labels: List[str]) -> Optional[str]:
    key = str(value or "").strip().lower()
    for label in labels:
        if label.strip().lower() == key:
            return label
    return None


def parse_run_judge_verdict(text: str, labels: List[str]) -> Dict[str, str]:
    raw = (text or "").strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL)
    blob = fenced.group(1) if fenced else raw
    start = blob.find("{")
    end = blob.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("Judge did not return JSON")
    data = json.loads(blob[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("Judge did not return a JSON object")
    winner = _normalize_winner(data.get("winner"), labels)
    if not winner:
        raise ValueError("Judge winner was not recognized")
    reason = str(data.get("reason") or "").strip()
    return {"winner": winner, "reason": reason[:1000]}


def make_databricks_run_judge(model: str = ANSWER_JUDGE_MODEL) -> Callable:
    from databricks_langchain import ChatDatabricks

    from core.utils import pat_workspace_client

    llm = ChatDatabricks(
        endpoint=model,
        workspace_client=pat_workspace_client(),
        temperature=0,
        max_tokens=400,
        stream=False,
    )

    def judge(question: str, answers: List[tuple]) -> Dict[str, str]:
        labels = [label for label, _ in answers]
        response = llm.invoke(judge_prompt_multi(question, answers))
        return parse_run_judge_verdict(_response_text(response), labels)

    return judge


def judge_questions(runs: List[dict], judge_fn: Callable) -> List[dict]:
    ordered_keys = []
    seen = set()
    for run in runs:
        for row in run.get("rows") or []:
            key = _question_key(row)
            if key not in seen:
                seen.add(key)
                ordered_keys.append(key)

    rows_by_run = []
    for run in runs:
        by_key = {_question_key(row): row for row in (run.get("rows") or [])}
        rows_by_run.append(by_key)

    results = []
    for key in ordered_keys:
        question_number = None
        question = ""
        question_text = ""
        answers = []
        for run, by_key in zip(runs, rows_by_run):
            row = by_key.get(key)
            if not row:
                continue
            if not question:
                question_number = row.get("question_number")
                question = row.get("question") or ""
                question_text = plain_text(row.get("question")) or question
            text = plain_text(row.get("rag_response"))
            if text:
                answers.append((run["label"], text))

        if len(answers) < 2:
            results.append(
                {
                    "question_number": question_number,
                    "question": question,
                    "winner": None,
                    "reason": "Fewer than two runs answered this question",
                }
            )
            continue

        try:
            verdict = judge_fn(question_text, answers)
            labels = [label for label, _ in answers]
            winner = _normalize_winner(verdict.get("winner"), labels)
            if not winner:
                raise ValueError("Judge winner was not recognized")
            results.append(
                {
                    "question_number": question_number,
                    "question": question,
                    "winner": winner,
                    "reason": str(verdict.get("reason") or "").strip()[:1000],
                }
            )
        except Exception as exc:
            results.append(
                {
                    "question_number": question_number,
                    "question": question,
                    "winner": None,
                    "reason": str(exc),
                }
            )

    return results


def judge_selected_runs(
    collection,
    eval_id,
    runs_payload: List[dict],
    judge: Optional[Callable] = None,
) -> dict:
    if not runs_payload or len(runs_payload) < 2:
        raise RunJudgeError("Select at least two runs to judge")

    try:
        oid = eval_id if isinstance(eval_id, ObjectId) else ObjectId(str(eval_id))
    except Exception as exc:
        raise RunJudgeError("Invalid evaluation id") from exc

    doc = collection.find_one({"_id": oid}, {"result": 1})
    if not doc:
        raise RunJudgeError("Evaluation not found", status_code=404)

    batches = doc.get("result") or []
    runs = []
    for entry in runs_payload:
        index = entry.get("result_index")
        label = entry.get("label")
        try:
            index = int(index)
        except (TypeError, ValueError):
            raise RunJudgeError("Invalid result_index")
        if index < 0 or index >= len(batches) or not isinstance(batches[index], list):
            raise RunJudgeError("Invalid result_index")
        if not label:
            raise RunJudgeError("Each run needs a label")
        runs.append({"label": label, "rows": batches[index]})

    rows = judge_questions(runs, judge or make_databricks_run_judge())

    return {
        "rows": rows,
        "judge_model": ANSWER_JUDGE_MODEL,
    }
