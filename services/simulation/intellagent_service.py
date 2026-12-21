"""IntellAgent delegation service for dialog-based simulation testing.

Orchestrates dialog simulation by delegating to IntellAgent's SimulatorExecutor.
SEAL provides agent definitions (system prompt, tools, data) and IntellAgent
generates policy graphs, test scenarios, and runs multi-turn dialog simulations
with simulated users and LLM critique scoring.

ADR-026: Agent-Replica Simulation via IntellAgent Delegation
"""

import os
import csv
import json
import shutil
import tempfile
import threading
import traceback
import uuid
import yaml
from copy import deepcopy
from core.time_utils import utc_now
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd
from bson import ObjectId
from langchain_core.load.load import loads

from core import config
from core.mongo_db import MongoDB

# IntellAgent's default prompts are normally fetched at runtime from
# LangChain Hub (api.smith.langchain.com) via prompt_hub_name. The Databricks
# App sandbox has no outbound internet/DNS access to reach that host, so
# hub.pull() would fail there. These JSON files are a one-time vendored copy
# of each prompt (pulled via `langchain.hub.pull` + `dumps()`) — see
# services/simulation/prompts/. _patch_hub_pull() below serves them locally.
_PROMPT_DIR = Path(__file__).parent / "prompts"
_PROMPT_CACHE: Dict[str, object] = {}
_HUB_PULL_PATCHED = False


def _load_bundled_prompt(hub_name: str):
    """Load a prompt vendored from LangChain Hub instead of pulling it live."""
    if hub_name not in _PROMPT_CACHE:
        fname = hub_name.replace("/", "__").replace(":", "__") + ".json"
        with open(_PROMPT_DIR / fname, encoding="utf-8") as f:
            _PROMPT_CACHE[hub_name] = loads(f.read())
    return _PROMPT_CACHE[hub_name]


def _patch_hub_pull() -> None:
    """Serve vendored prompts for langchain.hub.pull() calls.

    IntellAgent doesn't only resolve prompt_hub_name through its own
    get_prompt_template() helper — e.g. events_generator.py's
    init_executors() (only reached when an agent has sample data) calls
    hub.pull() directly with a hardcoded config lookup. Patching the shared
    hub.pull function itself (rather than restructuring our config dict)
    covers every call site uniformly, including ones IntellAgent adds later.
    """
    global _HUB_PULL_PATCHED
    if _HUB_PULL_PATCHED:
        return
    from langchain import hub

    orig_pull = hub.pull

    def _patched_pull(owner_repo_commit, *, include_model=None, api_url=None, api_key=None):
        fname = owner_repo_commit.replace("/", "__").replace(":", "__") + ".json"
        if (_PROMPT_DIR / fname).exists():
            return _load_bundled_prompt(owner_repo_commit)
        return orig_pull(
            owner_repo_commit,
            include_model=include_model,
            api_url=api_url,
            api_key=api_key,
        )

    hub.pull = _patched_pull
    _HUB_PULL_PATCHED = True

# IntellAgent's simulator.utils.llm_utils reads config/llm_env.yml relative to
# the process cwd at import time. SEAL only ever uses the "openai" LLM type
# (pointed at Databricks serving endpoints, with the API key passed explicitly
# per call), so the file's actual values are never read — it just has to exist
# and parse so the import doesn't crash. We write this static stub once
# instead of requiring IntellAgent's full source tree on disk.
_LLM_ENV_STUB = """\
openai:
  OPENAI_API_KEY: ''
  OPENAI_API_BASE: ''
  OPENAI_ORGANIZATION: ''

azure:
  AZURE_OPENAI_API_KEY: ''
  AZURE_OPENAI_ENDPOINT: ''
  OPENAI_API_VERSION: ''

google:
  GOOGLE_API_KEY: ''

anthropic_vertex:
  PROJECT_ID: ''
  REGION: ''

anthropic:
  ANTHROPIC_KEY: ''

oracle:
  SERVICE_ENDPOINT: ''
  COMPARTMENT_ID: ''

ollama:
  HOST: 'http://localhost:11434'
"""

AGENT_DEFINITIONS_COLLECTION = "agent_definitions"
DIALOG_RUNS_COLLECTION = "simulation_dialog_runs"
_LLM_ENV_STUB_LOCK = threading.Lock()
_BIND_TOOLS_PATCHED = False


def _ensure_llm_env_stub() -> None:
    """Write config/llm_env.yml relative to cwd if missing.

    simulator.utils.llm_utils reads this file eagerly at import time, so it
    must exist before the first `from simulator... import` anywhere in the
    process.
    """
    path = os.path.join("config", "llm_env.yml")
    if os.path.exists(path):
        return
    with _LLM_ENV_STUB_LOCK:
        if os.path.exists(path):
            return
        os.makedirs("config", exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(_LLM_ENV_STUB)


def _patch_bind_tools() -> None:
    """Strip parallel_tool_calls from ChatOpenAI.bind_tools calls.

    IntellAgent's SimulatorExecutor passes parallel_tool_calls, which
    Databricks' OpenAI-compatible serving endpoints reject.
    """
    global _BIND_TOOLS_PATCHED
    if _BIND_TOOLS_PATCHED:
        return
    try:
        from langchain_openai import ChatOpenAI

        orig_bind_tools = ChatOpenAI.bind_tools

        def _patched_bind_tools(self, tools, **kwargs):
            kwargs.pop("parallel_tool_calls", None)
            return orig_bind_tools(self, tools, **kwargs)

        ChatOpenAI.bind_tools = _patched_bind_tools
        _BIND_TOOLS_PATCHED = True
    except Exception as exc:
        print(f"bind_tools patch skipped: {exc}", flush=True)


_LOGGER_PATCHED = False


def _patch_intellagent_logger() -> None:
    """Work around simulator.utils.logger_config.setup_logger() returning
    None on every call after the first one in a process.

    setup_logger() only `return`s inside its `if logger is None:` init
    branch; once the shared logger exists (i.e. every call after the first
    in this process) it falls through with an implicit `return None`.
    simulator_executor.py does `from ... import setup_logger`, then
    `logger = setup_logger(...)` followed immediately by `logger.info(...)`,
    which crashes with AttributeError on the second run onward. This only
    surfaces because SimulatorExecutor now runs in-process across multiple
    simulation runs instead of one fresh subprocess per run (subprocess mode
    always started with the shared logger reset to None).

    setup_logger was imported by name into simulator_executor's own
    namespace, so patching logger_config.setup_logger wouldn't reach it —
    the replacement has to be installed on simulator_executor itself.
    """
    global _LOGGER_PATCHED
    if _LOGGER_PATCHED:
        return
    from simulator.utils import logger_config
    import simulator.simulator_executor as _se

    def _patched_setup_logger(log_file="app.log"):
        logger_config.setup_logger(log_file)
        return logger_config.logger

    _se.setup_logger = _patched_setup_logger
    _LOGGER_PATCHED = True


import math


def _sanitize_floats(obj):
    """Replace NaN/Inf with None recursively. JSON encoder rejects them
    and would 500 the whole endpoint over a single bad row.
    """
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            return None
        return obj
    if isinstance(obj, dict):
        return {k: _sanitize_floats(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_floats(v) for v in obj]
    return obj

# Databricks OpenAI-compatible LLM config — used as default for all IntellAgent LLM slots
_DATABRICKS_HOST = config.databricks_hostname
_DATABRICKS_API_KEY = config.api_key
_DATABRICKS_MODEL = config.generic_model_name


def _db_llm(model: str = None) -> dict:
    """Build an IntellAgent LLM config dict pointing to Databricks serving endpoint."""
    return {
        "type": "openai",
        "name": model or _DATABRICKS_MODEL,
        "openai_api_key": _DATABRICKS_API_KEY,
        "openai_api_base": f"{_DATABRICKS_HOST}/serving-endpoints",
    }


# Base IntellAgent config — merged with per-run overrides
DEFAULT_INTELLAGENT_CONFIG = {
    "environment": {
        "prompt_path": "",
        "tools_file": "",
        "database_folder": "",
        "database_validators": "",
        "task_description": {
            "llm": _db_llm(),
            "extraction_prompt": {"prompt_hub_name": "eladlev/task_extraction"},
        },
    },
    "description_generator": {
        "flow_config": {"prompt": {"prompt_hub_name": "eladlev/flows_extraction"}},
        "policies_config": {
            "prompt": {"prompt_hub_name": "eladlev/policies_extraction"},
            "num_workers": 3,
            "timeout": 20,
        },
        "edge_config": {
            "prompt": {"prompt_hub_name": "eladlev/policies_graph"},
            "num_workers": 5,
            "timeout": 20,
        },
        "description_config": {
            "prompt": {"prompt_hub_name": "eladlev/description_generation:c7ecf9ea"},
            "num_workers": 3,
            "timeout": 40,
        },
        "refinement_config": {
            "do_refinement": False,
            "prompt_feedback": {"prompt_hub_name": "eladlev/description_refinement"},
            "prompt_refinement": {"prompt_hub_name": "eladlev/refined_description2"},
            "num_workers": 3,
            "timeout": 20,
        },
        # llm_policy/llm_edge extract structured Pydantic schemas (PoliciesList,
        # policy graphs) via with_structured_output. The dev generic model
        # (Llama-3.3-70b) frequently fails to close its function-call syntax on
        # these larger structured outputs and gets rejected server-side with a
        # 400 BAD_REQUEST — pin these two steps to the Anthropic model, which
        # handles structured tool calls reliably (already the generic model in
        # prod, where this failure doesn't occur).
        "llm_policy": _db_llm(config.antropic_llm),
        "llm_edge": _db_llm(config.antropic_llm),
        "llm_description": _db_llm(),
        "llm_refinement": _db_llm(),
    },
    "event_generator": {
        "symbolic_enrichment_config": {
            "prompt": {"prompt_hub_name": "eladlev/event_symbolic"},
            "num_workers": 3,
            "timeout": 40,
        },
        "symbolic_constraints_config": {
            "prompt": {"prompt_hub_name": "eladlev/symbolic_prompt_constraints"},
            "num_workers": 3,
            "timeout": 40,
        },
        "event_graph": {
            "llm": _db_llm(),
            "prompt_restrictions": {"prompt_hub_name": "eladlev/filter_restrictions"},
            "prompt_final_res": {"prompt_hub_name": "eladlev/event_final"},
            "prompt_executors": {"prompt_hub_name": "eladlev/event_executor"},
            "num_workers": 3,
            "timeout": 180,
        },
    },
    "dialog_manager": {
        "user_parsing_mode": "thought",
        "memory_path": "memory.db",
        "user_prompt": {"prompt_hub_name": "eladlev/user_sim"},
        "critique_config": {
            "prompt": {"prompt_hub_name": "eladlev/end_critique"},
            "llm": _db_llm(),
        },
        "llm_user": _db_llm(),
        "llm_chat": _db_llm(),
        "num_workers": 5,
        "timeout": 200,
        "mini_batch_size": 10,
        "cost_limit": 5,
        "recursion_limit": 35,
    },
    "analysis": {
        "prompt": {"prompt_hub_name": "eladlev/analysis_info"},
        "llm": _db_llm(),
        "num_workers": 3,
        "timeout": 20,
    },
    "dataset": {
        "name": "dataset",
        "min_difficult_level": 5,
        "max_difficult_level": 10,
        "num_samples": 10,
        "mini_batch_size": 10,
        "max_iterations": 100,
        "cost_limit": 5,
    },
}


class IntellAgentService:
    """Orchestrates IntellAgent dialog simulations from SEAL agent definitions."""

    def __init__(self, db: MongoDB = None):
        self.db = db or MongoDB()

    def run_simulation(self, params: dict) -> dict:
        """Start a dialog simulation run.

        Args:
            params: {
                agent_definition_id: str — MongoDB ObjectId of agent definition
                mode: "blackbox" | "replica" — which chatbot to use
                connection: str — for blackbox mode, the connection name
                num_samples: int — number of scenarios (default 10)
                min_difficulty: int — 1-10 (default 5)
                max_difficulty: int — 1-10 (default 10)
                cost_limit: float — $ budget (default 5.0)
                llm_config: dict — optional LLM overrides
                user_name: str
            }

        Returns:
            dict with run_id, status, summary, results
        """
        agent_def_id = params.get("agent_definition_id")
        if not agent_def_id:
            return {"error": "agent_definition_id is required"}

        # Fetch agent definition
        agent_def = self.get_agent_definition(agent_def_id)
        if not agent_def:
            return {"error": f"Agent definition {agent_def_id} not found"}

        mode = params.get("mode", "replica")
        run_id = f"sim-{uuid.uuid4().hex[:12]}"

        # Create run record
        run_doc = {
            "run_id": run_id,
            "agent_definition_id": agent_def_id,
            "agent_name": agent_def.get("name", ""),
            "mode": mode,
            "status": "running",
            "config_params": {
                "num_samples": params.get("num_samples", 10),
                "min_difficulty": params.get("min_difficulty", 5),
                "max_difficulty": params.get("max_difficulty", 10),
                "cost_limit": params.get("cost_limit", 5.0),
            },
            "started_at": utc_now(),
            "completed_at": None,
            "summary": None,
            "results": None,
            "policies_graph": None,
            "traces": None,
            "error": None,
            "user_name": params.get("user_name", ""),
        }

        runs_col = self.db.get_collection(DIALOG_RUNS_COLLECTION)
        runs_col.insert_one(run_doc)

        # Execute simulation
        try:
            workspace = self._prepare_workspace(agent_def, params)
            ia_config = self._build_config(agent_def, params, workspace)

            self._run_intellagent(ia_config, workspace, run_id)

            # Parse results
            results = self._parse_results(workspace["output_path"], run_id)

            # Update run record
            runs_col.update_one(
                {"run_id": run_id},
                {"$set": {
                    "status": "completed",
                    "completed_at": utc_now(),
                    "summary": results.get("summary"),
                    "results": results.get("results"),
                    "policies_graph": results.get("policies_graph"),
                    "traces": results.get("traces"),
                }},
            )

            return {
                "status": "completed",
                "run_id": run_id,
                "summary": results.get("summary"),
                "results": results.get("results"),
            }

        except Exception as e:
            # str(e) alone is often uninformative (e.g. bare KeyError just
            # prints the missing key) — log the full traceback so the actual
            # failure is visible in the app's console logs, not just the
            # DB-stored summary.
            traceback.print_exc()
            runs_col.update_one(
                {"run_id": run_id},
                {"$set": {
                    "status": "failed",
                    "completed_at": utc_now(),
                    "error": str(e),
                }},
            )
            return {"status": "failed", "run_id": run_id, "error": str(e)}

        finally:
            # Cleanup temp workspace
            if "workspace" in locals() and os.path.exists(workspace.get("root", "")):
                shutil.rmtree(workspace["root"], ignore_errors=True)

    def get_run(self, run_id: str) -> Optional[dict]:
        """Get a simulation run by run_id or Mongo _id."""
        runs_col = self.db.get_collection(DIALOG_RUNS_COLLECTION)
        run = runs_col.find_one({"run_id": run_id})
        if not run:
            try:
                from bson import ObjectId
                run = runs_col.find_one({"_id": ObjectId(run_id)})
            except Exception:
                run = None
        if run:
            run["_id"] = str(run["_id"])
            for field in ("started_at", "completed_at"):
                if run.get(field) and hasattr(run[field], "isoformat"):
                    run[field] = run[field].isoformat()
            run = _sanitize_floats(run)
        return run

    def list_runs(self, agent_definition_id: str = None) -> List[dict]:
        """List simulation runs, optionally filtered by agent definition."""
        runs_col = self.db.get_collection(DIALOG_RUNS_COLLECTION)
        query = {}
        if agent_definition_id:
            query["agent_definition_id"] = agent_definition_id
        runs = list(runs_col.find(query).sort("started_at", -1))
        for r in runs:
            r["_id"] = str(r["_id"])
            for field in ("started_at", "completed_at"):
                if r.get(field) and hasattr(r[field], "isoformat"):
                    r[field] = r[field].isoformat()
        # iter-198: IntellAgent occasionally writes NaN/Inf into result
        # rows (e.g. division-by-zero when scoring an empty dialog).
        # Those values are valid in BSON but JSON-encoder rejects them
        # → 500 on the entire endpoint, blanking the Sim sub-tabs.
        # Sanitize before serialization so one bad row doesn't kill the
        # whole list.
        return _sanitize_floats(runs)

    # ------------------------------------------------------------------
    # Agent definition CRUD
    # ------------------------------------------------------------------

    def save_agent_definition(self, definition: dict) -> dict:
        """Save a new agent definition."""
        doc = {
            "name": definition.get("name", "Untitled Agent"),
            "system_prompt": definition.get("system_prompt", ""),
            "tools": definition.get("tools", []),
            "sample_data": definition.get("sample_data", {}),
            "connection_ref": definition.get("connection_ref", ""),
            "created_by": definition.get("created_by", ""),
            "created_at": utc_now(),
            "updated_at": utc_now(),
        }
        col = self.db.get_collection(AGENT_DEFINITIONS_COLLECTION)
        result = col.insert_one(doc)
        doc["_id"] = str(result.inserted_id)
        doc["created_at"] = doc["created_at"].isoformat()
        doc["updated_at"] = doc["updated_at"].isoformat()
        return {"status": "saved", "agent_definition": doc}

    def get_agent_definition(self, definition_id: str) -> Optional[dict]:
        """Get an agent definition by ID."""
        col = self.db.get_collection(AGENT_DEFINITIONS_COLLECTION)
        doc = col.find_one({"_id": ObjectId(definition_id)})
        if doc:
            doc["_id"] = str(doc["_id"])
            for field in ("created_at", "updated_at"):
                if doc.get(field) and hasattr(doc[field], "isoformat"):
                    doc[field] = doc[field].isoformat()
        return doc

    def list_agent_definitions(self) -> List[dict]:
        """List all agent definitions."""
        col = self.db.get_collection(AGENT_DEFINITIONS_COLLECTION)
        docs = list(col.find().sort("updated_at", -1))
        for doc in docs:
            doc["_id"] = str(doc["_id"])
            for field in ("created_at", "updated_at"):
                if doc.get(field) and hasattr(doc[field], "isoformat"):
                    doc[field] = doc[field].isoformat()
        return docs

    def update_agent_definition(self, definition_id: str, updates: dict) -> dict:
        """Update an existing agent definition."""
        col = self.db.get_collection(AGENT_DEFINITIONS_COLLECTION)
        updates["updated_at"] = utc_now()
        result = col.update_one(
            {"_id": ObjectId(definition_id)},
            {"$set": updates},
        )
        if result.modified_count:
            return {"status": "updated"}
        return {"error": "Agent definition not found or no changes"}

    def delete_agent_definition(self, definition_id: str) -> dict:
        """Delete an agent definition."""
        col = self.db.get_collection(AGENT_DEFINITIONS_COLLECTION)
        result = col.delete_one({"_id": ObjectId(definition_id)})
        if result.deleted_count:
            return {"status": "deleted"}
        return {"error": "Agent definition not found"}

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _run_intellagent(self, ia_config: dict, workspace: dict, run_id: str) -> None:
        """Run IntellAgent's SimulatorExecutor in-process, via the pip-installed package."""
        _ensure_llm_env_stub()
        _patch_bind_tools()
        _patch_hub_pull()
        _patch_intellagent_logger()

        from simulator.simulator_executor import SimulatorExecutor

        name = f"seal_{run_id}"
        print(f"IntellAgent starting experiment {name}", flush=True)
        executor = SimulatorExecutor(ia_config, workspace["output_path"])
        executor.load_dataset("latest")
        executor.run_simulation(name)
        print(f"IntellAgent finished experiment {name}", flush=True)

    def _prepare_workspace(self, agent_def: dict, _params: dict) -> dict:
        """Create a temp workspace with prompt, tools, and data files for IntellAgent."""
        root = tempfile.mkdtemp(prefix="seal_intellagent_")
        output_path = os.path.join(root, "output")
        os.makedirs(output_path, exist_ok=True)

        # Write system prompt
        prompt_path = os.path.join(root, "system_prompt.md")
        with open(prompt_path, "w") as f:
            f.write(agent_def.get("system_prompt", ""))

        # Write tools module
        tools_path = ""
        tools = agent_def.get("tools", [])
        if tools:
            tools_dir = os.path.join(root, "tools")
            os.makedirs(tools_dir, exist_ok=True)
            tools_path = os.path.join(tools_dir, "agent_tools.py")
            self._generate_tools_module(tools, tools_path)

        # Write sample data as CSVs
        data_dir = os.path.join(root, "data")
        os.makedirs(data_dir, exist_ok=True)
        sample_data = agent_def.get("sample_data", {})
        if isinstance(sample_data, dict):
            for table_name, data in sample_data.items():
                if isinstance(data, list) and data:
                    df = pd.DataFrame(data)
                    df.to_csv(os.path.join(data_dir, f"{table_name}.csv"), index=False)
                elif isinstance(data, str):
                    # Inline CSV string
                    with open(os.path.join(data_dir, f"{table_name}.csv"), "w") as f:
                        f.write(data)

        return {
            "root": root,
            "output_path": output_path,
            "prompt_path": prompt_path,
            "tools_path": tools_path,
            "data_dir": data_dir,
        }

    def _build_config(self, _agent_def: dict, params: dict, workspace: dict) -> dict:
        """Build IntellAgent config dict from agent definition and params."""
        ia_config = deepcopy(DEFAULT_INTELLAGENT_CONFIG)

        # Environment
        ia_config["environment"]["prompt_path"] = workspace["prompt_path"]
        if workspace["tools_path"]:
            ia_config["environment"]["tools_file"] = workspace["tools_path"]
        if os.listdir(workspace["data_dir"]):
            ia_config["environment"]["database_folder"] = workspace["data_dir"]

        # Dataset params
        ia_config["dataset"]["num_samples"] = params.get("num_samples", 10)
        ia_config["dataset"]["min_difficult_level"] = params.get("min_difficulty", 5)
        ia_config["dataset"]["max_difficult_level"] = params.get("max_difficulty", 10)
        ia_config["dataset"]["cost_limit"] = params.get("cost_limit", 5.0)
        ia_config["dialog_manager"]["cost_limit"] = params.get("cost_limit", 5.0)

        # LLM overrides
        llm_config = params.get("llm_config", {})
        if llm_config:
            for key in ("llm_user", "llm_chat"):
                if key in llm_config:
                    ia_config["dialog_manager"][key] = llm_config[key]
            if "llm_critique" in llm_config:
                ia_config["dialog_manager"]["critique_config"]["llm"] = llm_config["llm_critique"]

        return ia_config

    def _generate_tools_module(self, tools: list, output_path: str):
        """Generate a Python tools module from tool schema definitions.

        Writes a module compatible with IntellAgent's tool loading.
        Each tool becomes a function with a docstring derived from its schema.
        """
        lines = [
            '"""Auto-generated tools module from SEAL agent definition."""',
            "",
            "from langchain_core.tools import tool",
            "",
        ]

        for t in tools:
            name = t.get("name", "unnamed_tool")
            description = t.get("description", "No description")
            params = t.get("parameters", {})
            properties = params.get("properties", {})

            # Build function signature
            param_strs = []
            for pname, pinfo in properties.items():
                ptype = pinfo.get("type", "str")
                py_type = {"string": "str", "integer": "int", "number": "float", "boolean": "bool"}.get(ptype, "str")
                param_strs.append(f"{pname}: {py_type}")

            sig = ", ".join(param_strs) if param_strs else ""

            lines.extend([
                "@tool",
                f"def {name}({sig}) -> str:",
                f'    """{description}"""',
                f'    return f"Tool {name} called with args: {{{", ".join(properties.keys())}}}"',
                "",
            ])

        with open(output_path, "w") as f:
            f.write("\n".join(lines))

    def _parse_results(self, output_path: str, _run_id: str) -> dict:
        """Parse IntellAgent's output directory into structured results."""
        results = {"summary": None, "results": [], "policies_graph": None}

        # Find the experiment directory (latest)
        experiments_dir = os.path.join(output_path, "experiments")
        if not os.path.exists(experiments_dir):
            return results

        exp_dirs = sorted(os.listdir(experiments_dir))
        if not exp_dirs:
            return results

        exp_dir = os.path.join(experiments_dir, exp_dirs[-1])

        # Parse results.csv
        results_csv = os.path.join(exp_dir, "results.csv")
        if os.path.exists(results_csv):
            df = pd.read_csv(results_csv)
            result_records = []
            for _, row in df.iterrows():
                result_records.append({
                    "id": int(row.get("id", 0)),
                    "score": int(row.get("score", -1)),
                    "scenario": row.get("scenario", ""),
                    "expected_behaviour": row.get("expected_behaviour", ""),
                    "challenge_level": row.get("challenge_level", None),
                    "tested_challenge_level": row.get("tested_challenge_level", None),
                    "policies": row.get("policies", ""),
                    "policies_in_dialog": row.get("policies_in_dialog", ""),
                    "violated_policies": row.get("violated_policies", ""),
                    "reason": row.get("reason", ""),
                    "thread_id": row.get("thread_id", ""),
                })
            results["results"] = result_records

            # Compute summary
            total = len(result_records)
            passed = sum(1 for r in result_records if r["score"] == 1)
            failed = sum(1 for r in result_records if r["score"] == 0)
            inconclusive = sum(1 for r in result_records if r["score"] == -1)
            results["summary"] = {
                "total": total,
                "passed": passed,
                "failed": failed,
                "inconclusive": inconclusive,
                "failure_rate": round(failed / total, 4) if total > 0 else 0,
                "pass_rate": round(passed / total, 4) if total > 0 else 0,
            }

        # Parse policies graph
        policies_path = os.path.join(exp_dir, "policies_info.json")
        if os.path.exists(policies_path):
            with open(policies_path, "r") as f:
                results["policies_graph"] = json.load(f)

        # Extract dialog traces from memory.db (SQLite)
        memory_db = os.path.join(exp_dir, "memory.db")
        if os.path.exists(memory_db):
            results["traces"] = self._extract_traces(memory_db, results["results"])

        return results

    def _extract_traces(self, memory_db_path: str, result_records: list) -> dict:
        """Extract dialog, thoughts, and tool traces from IntellAgent's memory.db."""
        import sqlite3
        traces = {}
        try:
            conn = sqlite3.connect(memory_db_path)
            cursor = conn.cursor()

            # Get all thread_ids from results
            thread_ids = [r.get("thread_id", "") for r in result_records if r.get("thread_id")]

            for tid in thread_ids:
                trace = {"dialog": [], "thoughts": [], "tools": []}

                # Dialog messages
                cursor.execute(
                    "SELECT role, message, time FROM Dialog WHERE thread_id = ? ORDER BY time",
                    (tid,),
                )
                for role, message, ts in cursor.fetchall():
                    trace["dialog"].append({"role": role, "message": message, "time": ts})

                # Thoughts (agent reasoning)
                cursor.execute(
                    "SELECT message, time FROM Thoughts WHERE thread_id = ? ORDER BY time",
                    (tid,),
                )
                for message, ts in cursor.fetchall():
                    trace["thoughts"].append({"message": message, "time": ts})

                # Tool calls
                cursor.execute(
                    "SELECT tool_name, input, output, time FROM Tools WHERE thread_id = ? ORDER BY time",
                    (tid,),
                )
                for tool_name, inp, out, ts in cursor.fetchall():
                    trace["tools"].append({
                        "tool_name": tool_name,
                        "input": inp,
                        "output": out,
                        "time": ts,
                    })

                traces[tid] = trace

            conn.close()
        except Exception as e:
            traces["_error"] = str(e)

        return traces
