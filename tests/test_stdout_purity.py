import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
# Noise is emitted AFTER the guard is installed: print() and a raw write to fd 1.
CODE = ("import os; from meridian.transport import stdio; stdio.install_guard(); "
        "print('NOISE-PRINT'); os.write(1, b'NOISE-RAW\\n'); stdio.main()")


def _pump(stream, q):
    for line in iter(stream.readline, ""):
        q.put(line)


def test_stdout_contains_only_jsonrpc(db_file, monkeypatch):
    env = {**os.environ, "PYTHONPATH": str(SRC), "PYTHONUNBUFFERED": "1", "MERIDIAN_DB_PATH": str(db_file),
           "OPENAI_API_KEY": "", "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen([sys.executable, "-c", CODE], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", env=env)
    out_q, err_q = queue.Queue(), queue.Queue()
    for stream, q in ((proc.stdout, out_q), (proc.stderr, err_q)):
        threading.Thread(target=_pump, args=(stream, q), daemon=True).start()

    def send(msg):
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()

    lines, seen = [], set()

    def wait_for(msg_id, timeout=30):
        deadline = time.time() + timeout
        while msg_id not in seen and time.time() < deadline:
            try:
                line = out_q.get(timeout=0.5)
            except queue.Empty:
                continue
            lines.append(line)
            try:
                seen.add(json.loads(line).get("id"))
            except json.JSONDecodeError:
                pass
        assert msg_id in seen, f"no response for id {msg_id}; stdout so far: {lines!r}"

    try:
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "pytest", "version": "0"}}})
        wait_for(1)
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        wait_for(2)
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
    time.sleep(0.3)
    while not out_q.empty():
        lines.append(out_q.get())

    for line in lines:  # every stdout line must be valid JSON-RPC
        assert json.loads(line)["jsonrpc"] == "2.0", line
    assert "NOISE" not in "".join(lines)
    stderr = ""
    while not err_q.empty():
        stderr += err_q.get()
    assert "NOISE-PRINT" in stderr  # the stray print was redirected to stderr, not lost
