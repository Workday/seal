# stream every single chunk in background + give the final answer
import asyncio
import json
import sys
import uuid
from pathlib import Path

import requests
import websockets
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

load_dotenv(REPO_ROOT / ".env")

from core import config as _cfg  # noqa: E402

DATABRICKS_HOST = _cfg.databricks_hostname.rstrip("/")
CLIENT_ID = _cfg.databricks_client_id.strip()
CLIENT_SECRET = _cfg.databricks_client_secret.strip()

APP_URL = _cfg.success_companion_app_url
DEFAULT_USER = _cfg.gtm_companion_default_user or "api-client@example.com"
if not APP_URL:
    raise SystemExit(
        "Set SUCCESS_COMPANION_APP_URL in the environment or .env before running this script."
    )

WS_ENDPOINT = f"{APP_URL.replace('https://', 'wss://').rstrip('/')}/ws"


def get_oauth_token() -> str:
    token_url = f"{DATABRICKS_HOST.rstrip('/')}/oidc/v1/token"
    try:
        response = requests.post(
            token_url,
            data={"grant_type": "client_credentials", "scope": "all-apis"},
            auth=(CLIENT_ID, CLIENT_SECRET),
            timeout=15,
        )
        response.raise_for_status()
        return response.json().get("access_token", "")
    except Exception as e:
        raise RuntimeError(f"Failed to fetch Databricks OAuth token: {e}")


async def _read_final_message(ws):
    """(final_text_response, json_data_buffers) from the stream's last_message frame."""
    final_text_response = ""
    json_data_buffers = []
    async for raw_message in ws:
        try:
            event = json.loads(raw_message)
        except json.JSONDecodeError:
            continue
        custom_outputs = event.get("custom_outputs", {})
        msg_status = custom_outputs.get("message_status", "")
        msg_type = custom_outputs.get("message_type", "")
        content = event.get("delta", {}).get("content", "")

        # We ONLY capture the data when the server explicitly raises the final message flag
        if msg_status == "last_message":
            if msg_type == "text/json":
                json_data_buffers.append(content)
            else:
                final_text_response = content
            break
    return final_text_response, json_data_buffers


def _print_findings(final_text_response, json_data_buffers):
    # Print text findings cleanly
    if final_text_response:
        print("\n" + "="*40 + " FINAL RESPONSE " + "="*40 + "\n")
        print(final_text_response)

    # Print tabular JSON findings cleanly
    if json_data_buffers:
        print("\n\n📊 [Retrieved Data Records]:")
        full_raw_str = "".join(json_data_buffers).strip()
        try:
            parsed_json = json.loads(full_raw_str)
            print(json.dumps(parsed_json, indent=2))
        except Exception:
            print(full_raw_str)

    print("\n" + "=" * 96 + "\n--- Done ---")


async def ask_companion(question: str, model: str = None):
    try:
        oauth_token = get_oauth_token()
    except Exception as err:
        print(f"Authentication Error: {err}", file=sys.stderr)
        return

    conversation_id = str(uuid.uuid4())
    message_id = str(uuid.uuid4())
    user_email = DEFAULT_USER

    payload = {
        "conversation_id": conversation_id,
        "message_id": message_id,
        "temperature": 0.0,
        "agentic_flag": False,
        "isWorkflow": False,
        "stream": True,
        "messages": [{"role": "user", "content": question}]
    }
    if model:
        payload["model"] = model
        print(f"Requesting model override: {model}")

    headers = {
        "Authorization": f"Bearer {oauth_token}",
        "x-forwarded-preferred-username": user_email,
        "x-forwarded-access-token": oauth_token
    }

    print(f"Connecting to Databricks App via proxy loop at: {APP_URL}")
    print(f"Question: {question}\n")
    print("Processing request in background...", flush=True)

    try:
        async with websockets.connect(WS_ENDPOINT, additional_headers=headers) as ws:
            await ws.send(json.dumps(payload))
            final_text_response, json_data_buffers = await _read_final_message(ws)
            _print_findings(final_text_response, json_data_buffers)

    except Exception as e:
        print(f"\nConnection Error: {e}", file=sys.stderr)


if __name__ == "__main__":
    args = sys.argv[1:]
    model_arg = None
    if "--model" in args:
        i = args.index("--model")
        model_arg = args[i + 1] if i + 1 < len(args) else None
        args = args[:i] + args[i + 2:]

    if args:
        user_question = " ".join(args)
    else:
        user_question = input("Enter your question: ")

    if user_question.strip():
        asyncio.run(ask_companion(user_question, model=model_arg))
