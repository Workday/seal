"""Upload the Databricks Apps frontend build log to the deploying identity's
workspace home (``<home>/seal-build-logs/``) so it can be read without /logz.

Called from the root package.json ``build`` script. Never fails the build:
any error is printed and the script exits 0.

Usage: python build_log_upload.py <log_file> <status>
"""
import io
import sys
from datetime import datetime, timezone


def upload_build_log(log_path: str, status: str) -> str:
    """Upload the log; return a one-line result message. Never raises."""
    try:
        with open(log_path, "rb") as fh:
            body = fh.read()[-200_000:]  # keep the tail; enough for npm/vite errors
    except OSError as exc:
        body = f"could not read {log_path}: {exc}".encode()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    content = f"status={status}\nutc={stamp}\n\n".encode() + body
    try:
        from databricks.sdk import WorkspaceClient
        from databricks.sdk.service.workspace import ImportFormat

        w = WorkspaceClient()
        home = f"/Workspace/Users/{w.current_user.me().user_name}/seal-build-logs"
        w.workspace.mkdirs(home)
        for name in (f"frontend-build-{stamp}-{status}.log", "latest.log"):
            w.workspace.upload(f"{home}/{name}", io.BytesIO(content),
                               format=ImportFormat.AUTO, overwrite=True)
        return f"SEAL build log uploaded to {home}/latest.log"
    except Exception as exc:  # never break the deploy over logging
        return f"SEAL build log upload skipped: {exc}"


def main() -> None:
    log_path = sys.argv[1] if len(sys.argv) > 1 else "frontend-build.log"
    status = sys.argv[2] if len(sys.argv) > 2 else "UNKNOWN"
    print(upload_build_log(log_path, status))


if __name__ == "__main__":
    main()
