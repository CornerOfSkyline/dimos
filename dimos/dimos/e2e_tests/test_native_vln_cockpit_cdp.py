# Copyright 2026 Dimensional Inc.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Real-browser check of the native reference cockpit image chain.

Runs the CPU fixture stack (no Isaac, no model, no GPU) and drives Chromium
through the DevTools protocol. Success requires the served cockpit to show a
connected session and a non-placeholder video canvas whose badge reports
frames per second. This is the check that distinguishes a real
ReferenceWorld -> RelayBridge -> WebTransport -> browser frame from a
screenshot taken before the first frame arrives.

Opt in with the ``web_browser`` marker and a Chrome/Chromium binary:
``M3_05_CHROME=/path/to/chrome pytest -m web_browser ...``.
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import urllib.request

import numpy as np
from PIL import Image as PILImage
import pytest

websocket = pytest.importorskip("websocket")
pytestmark = pytest.mark.web_browser

COCKPIT = "http://127.0.0.1:7782/"
MCP_PORT = 9994
CDP_PORT = 9223


def _chrome() -> str | None:
    explicit = os.environ.get("M3_05_CHROME")
    if explicit and Path(explicit).exists():
        return explicit
    for pattern in (
            "/home/zjf/.cache/ms-playwright/chromium-*/chrome-linux/chrome",
            "/usr/bin/chromium", "/usr/bin/chromium-browser",
            "/usr/bin/google-chrome"):
        matches = list(Path("/").glob(pattern.lstrip("/")))
        if matches:
            return str(matches[0])
    return shutil.which("chromium") or shutil.which("google-chrome")


@pytest.fixture
def fixture_stack(tmp_path: Path):
    image = tmp_path / "frame.png"
    PILImage.fromarray(
        np.full((64, 64, 3), (40, 160, 220), dtype=np.uint8)).save(image)
    (tmp_path / "fixture.json").write_text(json.dumps({
        "initial_pose": {"x": 0.0, "y": 0.0, "yaw_rad": 0.0},
        "captures": [str(image)]}))
    (tmp_path / "agent.json").write_text(json.dumps({
        "responses": [{"content": "ready", "tool_calls": []}]}))
    map_npz = tmp_path / "map.npz"
    np.savez(map_npz,
             obstacle=np.zeros((400, 400), dtype=bool),
             support=np.ones((400, 400), dtype=bool),
             origin=np.array([-2.0, -2.0]), resolution=np.array(0.02),
             footprint=np.array([-0.1, 0.1, -0.1, 0.1]))
    root = Path(__file__).resolve().parents[2]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(root)
    env["LD_LIBRARY_PATH"] = (
        "/home/zjf/workspace/dimos_ws/libs"
        + (":" + env["LD_LIBRARY_PATH"]
           if env.get("LD_LIBRARY_PATH") else ""))
    proc = subprocess.Popen([
        sys.executable, "-m", "dimos.cli.dimos", "run",
        "native-vln-reference-cockpit",
        "--transport", "zenoh", "--viewer", "none",
        "--zenoh-domain", f"m3-05-1-cdp-{os.getpid()}",
        "--serve-coordinator-rpc", "false",
        "--listen-host", "127.0.0.1", "--n-workers", "6",
        "--mcpserver.port", str(MCP_PORT),
        "--referenceworld.offline-fixture", str(tmp_path / "fixture.json"),
        "--referenceworld.map-npz", str(map_npz),
        "--referenceworld.capture-hz", "5",
        "--referenceworld.image-width", "64",
        "--referenceworld.image-height", "64",
        "--agent.model-fixture", str(tmp_path / "agent.json"),
    ], env=env, start_new_session=True,
        stdout=(tmp_path / "dimos.log").open("w"),
        stderr=subprocess.STDOUT)
    try:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(COCKPIT + "api/info",
                                            timeout=2) as response:
                    if response.status == 200:
                        break
            except Exception:
                time.sleep(0.5)
        else:
            raise AssertionError("cockpit did not become ready")
        yield tmp_path
    finally:
        try:
            os.killpg(proc.pid, 15)
        except ProcessLookupError:
            pass
        proc.wait(timeout=10)


def test_cockpit_receives_real_video_frames(fixture_stack: Path) -> None:
    chrome = _chrome()
    if chrome is None:
        pytest.skip("no Chrome/Chromium binary; set M3_05_CHROME")
    profile = fixture_stack / "profile"
    browser = subprocess.Popen([
        chrome, "--headless=new", "--no-sandbox", "--disable-gpu",
        "--ignore-certificate-errors", "--remote-allow-origins=*",
        f"--remote-debugging-port={CDP_PORT}",
        f"--user-data-dir={profile}", "--window-size=1600,900", COCKPIT,
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ws = None
    try:
        target = None
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and target is None:
            try:
                with urllib.request.urlopen(
                        f"http://127.0.0.1:{CDP_PORT}/json/list",
                        timeout=2) as response:
                    pages = json.loads(response.read())
                target = next(
                    (page for page in pages if page.get("type") == "page"),
                    None)
            except Exception:
                time.sleep(0.5)
        assert target is not None
        ws = websocket.create_connection(target["webSocketDebuggerUrl"],
                                         timeout=30)

        def call(method: str, params: dict | None = None) -> dict:
            nonlocal request_id
            request_id += 1
            payload: dict = {"id": request_id, "method": method}
            if params is not None:
                payload["params"] = params
            ws.send(json.dumps(payload))
            while True:
                message = json.loads(ws.recv())
                if message.get("id") == request_id:
                    return message

        request_id = 0
        call("Runtime.enable")
        call("Page.enable")
        call("Page.navigate", {"url": COCKPIT})
        expression = """(() => {
          const canvas = document.querySelector(
            '[data-testid="video-color_image-canvas"]');
          return {
            status: document.querySelector(
              '[data-testid="status"]')?.dataset.phase,
            w: canvas ? canvas.width : 0,
            h: canvas ? canvas.height : 0,
            badge: document.querySelector(
              '[data-testid="video-color_image-badge"]')?.innerText || '',
            png: canvas ? canvas.toDataURL() : '',
          };
        })()"""
        deadline = time.monotonic() + 60
        value: dict = {}
        while time.monotonic() < deadline:
            time.sleep(1)
            message = call("Runtime.evaluate",
                           {"expression": expression, "returnByValue": True})
            value = message["result"]["result"].get("value") or {}
            if (value.get("status") == "connected"
                    and value.get("w") == 64 and value.get("h") == 64
                    and "fps" in (value.get("badge") or "")
                    and (value.get("png") or "").startswith(
                        "data:image/png;base64,")):
                break
        assert value.get("status") == "connected", value
        assert value.get("w") == 64 and value.get("h") == 64, value
        assert "fps" in value.get("badge", ""), value
        assert value.get("png", "").startswith("data:image/png;base64,"), value
        (fixture_stack / "browser_frame.png").write_bytes(
            base64.b64decode(value["png"].split(",", 1)[1]))
    finally:
        if ws is not None:
            ws.close()
        browser.terminate()
        browser.wait(timeout=10)
