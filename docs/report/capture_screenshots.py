"""Capture genuine screenshots of the running VeriClaim workspace (for the technical report).

Prerequisite, in another terminal (offline, no key)::

    $env:VERICLAIM_IGNORE_DOTENV = "1"
    uv run streamlit run app/main.py --server.headless true --server.port 8512

Then::

    uv run python docs/report/capture_screenshots.py --url http://127.0.0.1:8512 --chrome <path>

Drives an installed Chrome or Edge through the DevTools protocol (``websockets`` is already a
Streamlit dependency): it selects claims, presses the real buttons and opens the real tabs,
then saves what the browser displays. Nothing is drawn or edited afterwards. Output:
``docs/report/screenshots/*.png``.
"""

from __future__ import annotations

import argparse
import base64
import json
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

from websockets.sync.client import connect

OUT = Path(__file__).resolve().parent / "screenshots"
PORT = 9333


class Browser:
    def __init__(self, ws: Any) -> None:
        self.ws = ws
        self.n = 0

    def call(self, method: str, **params: Any) -> dict[str, Any]:
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == self.n:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})

    def js(self, expression: str) -> Any:
        res = self.call("Runtime.evaluate", expression=expression, returnByValue=True)
        return res.get("result", {}).get("value")

    def wait_for(self, expression: str, timeout: float = 30.0) -> None:
        end = time.time() + timeout
        while time.time() < end:
            if self.js(expression):
                return
            time.sleep(0.5)
        raise TimeoutError(expression)

    def idle(self, settle: float = 1.5, timeout: float = 60.0) -> None:
        """Wait until Streamlit reports no running script, then let the page settle."""
        time.sleep(0.8)
        self.wait_for(
            '!document.querySelector(\'[data-testid="stStatusWidget"] [data-testid="stStatusWidgetRunningIcon"]\')'
            " && !document.querySelector('[data-testid=\"stSkeleton\"]')",
            timeout,
        )
        time.sleep(settle)

    def click_text(self, selector: str, text: str) -> None:
        found = self.js(
            "(() => {const els=[...document.querySelectorAll(%s)];"
            "const el=els.find(e=>e.innerText.trim().startsWith(%s));"
            "if(!el) return false; el.scrollIntoView({block:'center'}); el.click(); return true;})()"
            % (json.dumps(selector), json.dumps(text))
        )
        if not found:
            raise RuntimeError(f"no {selector} with text {text!r}")

    def mouse(self, x: float, y: float) -> None:
        for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)
            time.sleep(0.05)

    def center(self, expression: str) -> tuple[float, float]:
        box = self.js(
            "(() => {const el=%s; if(!el) return null; el.scrollIntoView({block:'center'});"
            "const r=el.getBoundingClientRect(); return [r.x+r.width/2, r.y+r.height/2];})()"
            % expression
        )
        if not box:
            raise RuntimeError(f"element not found: {expression}")
        return box[0], box[1]

    def choose(self, label: str, option: str) -> None:
        """Pick an option in a Streamlit selectbox identified by its label (real clicks)."""
        x, y = self.center(
            "[...document.querySelectorAll('[data-testid=\"stSelectbox\"]')]"
            ".find(b=>b.querySelector('input')?.getAttribute('aria-label')===%s)"
            "?.querySelector('button[aria-label=\"Open\"]')" % json.dumps(label)
        )
        self.mouse(x, y)
        time.sleep(0.8)
        x, y = self.center(
            "[...document.querySelectorAll('[role=\"option\"]')]"
            ".find(o=>o.innerText.trim().startsWith(%s))" % json.dumps(option)
        )
        self.mouse(x, y)
        self.idle(1.0)

    def top(self) -> None:
        self.js(
            "document.querySelector('section.main, [data-testid=\"stMain\"]')?.scrollTo(0,0); window.scrollTo(0,0)"
        )
        time.sleep(0.4)

    def scroll_to(self, selector: str, text: str) -> None:
        self.js(
            "(() => {const el=[...document.querySelectorAll(%s)].find(e=>e.innerText.trim().startsWith(%s));"
            "if(el) el.scrollIntoView({block:'start'});})()"
            % (json.dumps(selector), json.dumps(text))
        )
        time.sleep(0.6)

    def shot(self, name: str) -> None:
        data = self.call("Page.captureScreenshot", format="png")["data"]
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / f"{name}.png").write_bytes(base64.b64decode(data))
        print("saved", name)


def analyze(b: Browser, claim: str, mode: str) -> None:
    b.top()
    b.click_text("[role='tab']", "Official claims")
    b.choose("Claim", claim)
    b.click_text("label", mode)
    b.idle(0.5)
    b.click_text("button", "Analyze claim")
    b.idle(2.5)
    b.wait_for(
        "[...document.querySelectorAll('[role=\"tab\"]')].some(t=>t.innerText.includes('Decision Overview'))"
    )


def tab(b: Browser, name: str, settle: float = 2.0) -> None:
    b.click_text("[role='tab']", name)
    b.idle(settle)
    b.scroll_to("[role='tab']", name)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--url", default="http://127.0.0.1:8512")
    p.add_argument("--chrome", required=True, help="path to chrome.exe or msedge.exe")
    a = p.parse_args(argv)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        proc = subprocess.Popen(
            [
                a.chrome,
                "--headless=new",
                f"--remote-debugging-port={PORT}",
                f"--user-data-dir={profile}",
                "--window-size=1600,1000",
                "--hide-scrollbars",
                "--no-first-run",
                "--disable-extensions",
                "about:blank",
            ]
        )
        try:
            for _ in range(40):
                try:
                    with urllib.request.urlopen(
                        f"http://127.0.0.1:{PORT}/json/list", timeout=2
                    ) as r:
                        pages = [t for t in json.load(r) if t["type"] == "page"]
                    if pages:
                        break
                except OSError:
                    time.sleep(0.5)
            ws = connect(pages[0]["webSocketDebuggerUrl"], max_size=64 * 1024 * 1024)
            b = Browser(ws)
            b.call("Page.enable")
            b.call(
                "Emulation.setDeviceMetricsOverride",
                width=1600,
                height=1000,
                deviceScaleFactor=1,
                mobile=False,
            )
            b.call("Page.navigate", url=a.url)
            b.wait_for("!!document.querySelector('[data-testid=\"stSidebar\"]')", 60)
            b.idle(3)
            b.shot("01-workspace-start")

            analyze(b, "CLM-SYN-001", "Deterministic")
            b.top()
            b.scroll_to("[role='tab']", "Decision Overview")
            b.shot("02-syn001-decision-overview")
            tab(b, "Evidence Explorer")
            b.shot("03-syn001-evidence-explorer")
            tab(b, "EvidenceGraph", 3.0)
            b.shot("04-syn001-evidencegraph")
            tab(b, "Contract Intelligence")
            b.shot("05-syn001-contract-intelligence")
            tab(b, "Audit and Replay")
            b.shot("06-syn001-audit")

            analyze(b, "CLM-SYN-002", "Deterministic")
            tab(b, "Decision Overview")
            b.shot("07-syn002-human-review")
            tab(b, "Advisor and What-If Lab")
            b.shot("08-syn002-advisor-whatif")

            analyze(b, "CLM-SYN-003", "Deterministic")
            tab(b, "Decision Overview")
            b.shot("09-syn003-fraud-review")
            tab(b, "FraudDNA")
            b.shot("10-syn003-frauddna")

            analyze(b, "CLM-SYN-001", "Simulation")
            tab(b, "Evidence Explorer", 3.0)
            b.scroll_to("h4, h3, [data-testid='stMarkdownContainer'] p", "Visual grounding")
            b.shot("11-syn001-simulated-visual-grounding")

            b.click_text("label", "Evaluation Center")
            b.idle(3)
            b.top()
            b.shot("12-evaluation-center")
            ws.close()
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
    return 0


if __name__ == "__main__":
    sys.exit(main())
