"""Pure Python replacement for Jobs/run_suite.ipynb.

Runs all evaluations in a suite by directly calling EvaluationService,
then aggregates results back into the suite document.
"""

from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
from bson import ObjectId

from core import config
from core.mongo_db import MongoDB
from services.evaluation_service import EvaluationService


class SuiteService:
    def __init__(self, db: MongoDB = None):
        self.db = db or MongoDB()
        self.eval_service = EvaluationService(self.db)

    def run_suite(self, suite_id: str) -> dict:
        """Run all evaluations in a suite, collect results, update suite document."""
        suite_collection = self.db.get_collection(config.suite_collection)
        evaluation_collection = self.db.get_collection(config.evaluation_collection)

        result = list(suite_collection.find({"_id": ObjectId(suite_id)}))
        if not result:
            return {"result_state": "FAILED", "error": "Suite not found"}

        suite_data = result[0].get("data", [])
        if not suite_data:
            return {"result_state": "FAILED", "error": "Suite has no evaluations"}

        eval_results = []
        errors = []

        # Run evaluations concurrently
        with ThreadPoolExecutor(max_workers=4) as executor:
            future_to_eval = {}
            for item in suite_data:
                eval_params = {
                    "_id": item["_id"],
                    "connection": item.get("connection") or item.get("target_system", ""),
                    "evaluation_name": item["evaluation_name"],
                    "user_name": item["user_name"],
                    "question_set_id": item["question_set_id"],
                    "creation_date": item.get("creation_date", ""),
                }
                future = executor.submit(self.eval_service.run_evaluation, eval_params)
                future_to_eval[future] = item

            for future in as_completed(future_to_eval):
                item = future_to_eval[future]
                eval_id = item["_id"]
                eval_name = item.get("evaluation_name", "")
                try:
                    future.result()
                    # Fetch latest result from evaluation collection
                    latest_result = evaluation_collection.find_one(
                        {"_id": ObjectId(eval_id)}, {"result": {"$slice": -1}}
                    )
                    latest = (
                        latest_result["result"][0]
                        if latest_result and "result" in latest_result
                        else None
                    )
                    eval_results.append(
                        {
                            "evaluation_id": str(eval_id),
                            "evaluation_name": eval_name,
                            "result": latest,
                            "run_time": datetime.now(),
                        }
                    )
                except Exception as e:
                    errors.append({"evaluation_id": str(eval_id), "error": str(e)})
                    eval_results.append(
                        {
                            "evaluation_id": str(eval_id),
                            "evaluation_name": eval_name,
                            "result": None,
                            "run_time": datetime.now(),
                        }
                    )

        # Append results to suite
        suite_collection.update_one(
            {"_id": ObjectId(suite_id)},
            {"$push": {"suite_result": eval_results}},
        )

        if errors:
            return {"result_state": "PARTIAL", "errors": errors}
        return {"result_state": "SUCCESS"}
