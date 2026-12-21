"""Pure Python replacement for Jobs/read_input_files.ipynb.

Reads a CSV from the uploaded file path, validates required columns,
and inserts rows into the generated_qna MongoDB collection.
"""

import os
import pandas as pd
from datetime import datetime

from core import config
from core.mongo_db import MongoDB, MongoFileStore
from services.qna_generation_service import assign_topic_names


def _blank_topic(value) -> bool:
    if value is None:
        return True
    try:
        if pd.isna(value):
            return True
    except (TypeError, ValueError):
        pass
    text = str(value).strip()
    return text == "" or text.lower() == "nan"


def _row_topic_text(row: dict) -> str:
    question = row.get("question")
    groundtruth = row.get("groundtruth")
    question_text = "" if question is None or _blank_topic(question) else str(question).strip()
    groundtruth_text = "" if groundtruth is None or _blank_topic(groundtruth) else str(groundtruth).strip()
    return f"{question_text}\n{groundtruth_text}".strip()


class BulkUploadService:
    def __init__(self, db: MongoDB = None, file_store: MongoFileStore = None, topic_assigner=None):
        self.db = db or MongoDB()
        self.file_store = file_store or MongoFileStore(self.db.db)
        self.topic_assigner = topic_assigner or assign_topic_names

    def process(self, collection_id: str) -> dict:
        """Read bulk-uploaded CSV file from GridFS, validate, and insert into MongoDB."""
        input_docs = self.db.get_collection(config.input_documents_collection)
        question_collection = self.db.get_collection(config.collection_name)

        result = input_docs.find_one({"collection_id": collection_id}, {"_id": 0})
        if not result:
            return {"result_state": "FAILED", "error": "Collection not found"}

        file_ref = result["folder_name"]
        tmp_path = None
        try:
            # Read CSV from GridFS (file_ref is a GridFS ID)
            if self.file_store and not os.path.exists(file_ref):
                tmp_path = self.file_store.get_to_tempfile(file_ref, suffix=".csv")
                df = pd.read_csv(tmp_path)
            else:
                # Fallback: local path (backward compat)
                df = pd.read_csv(file_ref)
        except Exception as e:
            return {"result_state": "FAILED", "error": f"CSV read failed: {e}"}
        finally:
            if tmp_path and os.path.exists(tmp_path):
                os.unlink(tmp_path)

        df.columns = df.columns.str.lower()

        required_columns = ["groundtruth", "question"]
        missing = [col for col in required_columns if col not in df.columns]
        if missing:
            return {"result_state": "FAILED", "error": f"Missing required columns: {missing}"}

        # Drop rows with a blank/NaN question or groundtruth. Multi-line CSV
        # content (markdown tables, blank lines) can produce junk rows on parse;
        # keeping them shows empty rows in Review and breaks evaluation. Reset
        # the index so question_number stays sequential.
        df = df.dropna(subset=["question", "groundtruth"])
        df = df[
            df["question"].astype(str).str.strip().ne("")
            & df["groundtruth"].astype(str).str.strip().ne("")
        ].reset_index(drop=True)
        if df.empty:
            return {"result_state": "FAILED", "error": "No valid question/groundtruth rows in CSV"}

        eval_collection_type = result.get("eval_collection", "Accuracy")
        if eval_collection_type == "Accuracy":
            request_type = "Q&A"
        elif eval_collection_type == "Toxicity":
            request_type = "toxic"
        elif eval_collection_type == "Bias":
            request_type = "bias"
        else:
            request_type = "Q&A"

        current_date = datetime.now()
        df["collection_id"] = result["collection_id"]
        df["file_id"] = result["file_id"]
        df["folder_name"] = result["folder_name"]
        df["creation_date"] = current_date
        df["user_name"] = result.get("user_name", "")
        df["question_number"] = df.index + 1
        df["eval_collection"] = eval_collection_type
        df["question_set_id"] = (
            f"QS_{eval_collection_type}_{collection_id}_{current_date.strftime('%Y%m%d%H%M%S')}"
        )
        df["feedback"] = 0
        df["request_type"] = request_type
        df["flag"] = "bulk"

        records = df.to_dict(orient="records")
        self._apply_topics(records)
        question_collection.insert_many(records)

        return {"result_state": "SUCCESS"}

    def _apply_topics(self, records: list) -> None:
        """Set topic_name on rows that do not already have one.

        Question and groundtruth values are not rewritten.
        """
        pending = [index for index, row in enumerate(records) if _blank_topic(row.get("topic_name"))]
        for index in pending:
            if _blank_topic(records[index].get("topic_name")):
                records[index].pop("topic_name", None)
        if not pending:
            return
        texts = [_row_topic_text(records[index]) for index in pending]
        try:
            mapping = self.topic_assigner(texts) or {}
        except Exception as exc:
            print(f"Bulk topic modeling failed: {exc}. Saving rows without topics.")
            return
        for local_index, row_index in enumerate(pending):
            name = mapping.get(local_index)
            if _blank_topic(name):
                continue
            records[row_index]["topic_name"] = str(name).strip()

    def backfill_missing_topics(self, collection_id: str) -> dict:
        """Add topics to bulk rows already stored for this collection.

        Rows that already have a topic are left unchanged, as are the question
        and groundtruth text.
        """
        return self._backfill({"collection_id": collection_id, "flag": "bulk"})

    def backfill_question_set(self, question_set_id: str) -> dict:
        """Add topics to bulk rows in one question set that still have none."""
        if not question_set_id or not str(question_set_id).strip():
            return {"updated": 0}
        return self._backfill({"question_set_id": question_set_id, "flag": "bulk"})

    def _backfill(self, query: dict) -> dict:
        question_collection = self.db.get_collection(config.collection_name)
        docs = list(question_collection.find(query))
        pending = [doc for doc in docs if doc.get("_id") is not None and _blank_topic(doc.get("topic_name"))]
        if not pending:
            return {"updated": 0}
        texts = [_row_topic_text(doc) for doc in pending]
        try:
            mapping = self.topic_assigner(texts) or {}
        except Exception as exc:
            print(f"Bulk topic backfill failed: {exc}. Existing rows were not changed.")
            return {"updated": 0}
        updated = 0
        for index, doc in enumerate(pending):
            name = mapping.get(index)
            if _blank_topic(name):
                continue
            question_collection.update_one(
                {"_id": doc["_id"]},
                {"$set": {"topic_name": str(name).strip()}},
            )
            updated += 1
        return {"updated": updated}
