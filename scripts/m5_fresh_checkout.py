"""AT-18: fresh-evaluator startup in a disposable copy of the repository (no .env, no key).

    uv run python scripts/m5_fresh_checkout.py

Copies the files git would publish (tracked + untracked, never ignored ones such as .env or
.venv) to a temporary folder, runs ``uv sync --locked`` there with an isolated virtual
environment, starts ``streamlit run app/main.py`` headless on a free port, checks the health
endpoint and the page, analyzes CLM-SYN-001 with the copy's own Python, then deletes the copy.
Writes results/m5/fresh-checkout.json. Uses the local uv cache; no Gemini request.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _stop_tree(proc: subprocess.Popen) -> None:  # type: ignore[type-arg]
    """Stop the server and its children (uv run spawns streamlit as a child process)."""
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, check=False
        )
    else:
        proc.terminate()
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()


def main() -> int:
    files = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    result: dict[str, object] = {"files_copied": 0, "steps": []}
    with tempfile.TemporaryDirectory(prefix="vericlaim-fresh-", ignore_cleanup_errors=True) as tmp:
        root = Path(tmp) / "checkout"
        for rel in files:
            src = REPO / rel
            if src.is_file():
                dst = root / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                result["files_copied"] = int(result["files_copied"]) + 1
        result["env_file_present"] = (root / ".env").exists()
        result["venv_present"] = (root / ".venv").exists()
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("GEMINI_", "AI_", "VIRTUAL_ENV"))
        }
        t0 = time.perf_counter()
        sync = subprocess.run(
            ["uv", "sync", "--locked"],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        result["steps"].append(
            {
                "step": "uv sync --locked",
                "ok": sync.returncode == 0,
                "seconds": round(time.perf_counter() - t0, 1),
            }
        )  # type: ignore[union-attr]
        if sync.returncode != 0:
            result["ok"] = False
            result["error"] = sync.stderr[-500:]
        else:
            port = _free_port()
            venv_python = (
                root / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
            )
            proc = subprocess.Popen(
                [
                    str(venv_python),
                    "-m",
                    "streamlit",
                    "run",
                    "app/main.py",
                    "--server.port",
                    str(port),
                    "--server.headless",
                    "true",
                ],
                cwd=root,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            health, page = None, None
            try:
                for _ in range(60):
                    time.sleep(1)
                    try:
                        with urllib.request.urlopen(
                            f"http://127.0.0.1:{port}/_stcore/health", timeout=2
                        ) as r:
                            health = r.read().decode()
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as r:
                            page = r.status
                        break
                    except OSError:
                        continue
            finally:
                _stop_tree(proc)
            result["steps"].append(
                {
                    "step": "streamlit run app/main.py",
                    "health": health,
                    "page_status": page,
                    "ok": health == "ok" and page == 200,
                }
            )  # type: ignore[union-attr]
            probe = (
                "from vericlaim.pipeline.coordinator import Coordinator;"
                "from vericlaim.pipeline.models import AnalysisRequest;"
                "r=Coordinator().analyze(AnalysisRequest(claim_id='CLM-SYN-001'));"
                "print(r.status.value, r.published, r.reasoning.decision.eligible_amount_eur)"
            )
            ana = subprocess.run(
                ["uv", "run", "python", "-c", probe],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            result["steps"].append(
                {
                    "step": "analyze CLM-SYN-001 (deterministic)",
                    "output": ana.stdout.strip(),
                    "ok": ana.stdout.strip() == "decided True 1550.0",
                }
            )  # type: ignore[union-attr]
            result["ok"] = all(s["ok"] for s in result["steps"])  # type: ignore[union-attr]
    result["note"] = (
        "Disposable copy on the developer machine with the local uv cache. Not a "
        "second-machine install; the teammate test is still pending."
    )
    result["python"] = sys.version.split()[0]
    out = REPO / "results" / "m5" / "fresh-checkout.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
