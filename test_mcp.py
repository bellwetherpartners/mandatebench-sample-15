#!/usr/bin/env python3
"""End-to-end stdio test for the MandateBench MCP server (stdlib only).

Launches ``mcp_server.py`` as a real subprocess and talks to it over stdin/stdout
exactly as an MCP client does:

    initialize -> notifications/initialized -> ping -> tools/list
    -> tools/call list_tasks -> tools/call get_task -> tools/call grade_submission
    -> error paths -> shutdown

USAGE
    python3 test_mcp.py                         # run the test, print PASS lines
    python3 test_mcp.py --transcript out.json   # also save the full request/response transcript
    python3 test_mcp.py --server ./mcp_server.py --tasks other.jsonl
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys
import threading
import queue

HERE = os.path.dirname(os.path.abspath(__file__))
TIMEOUT = 20.0


class StdioClient:
    """Minimal MCP stdio client: newline-delimited JSON-RPC 2.0 over a subprocess's pipes."""

    def __init__(self, server_path, extra_args=()):
        cmd = [sys.executable, "-u", server_path] + list(extra_args)
        self.cmd = cmd
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=os.path.dirname(os.path.abspath(server_path)) or HERE,
        )
        self._lines = queue.Queue()
        self._stderr = []
        threading.Thread(target=self._pump_stdout, daemon=True).start()
        threading.Thread(target=self._pump_stderr, daemon=True).start()

    def _pump_stdout(self):
        for line in self.proc.stdout:
            self._lines.put(line)

    def _pump_stderr(self):
        for line in self.proc.stderr:
            self._stderr.append(line.decode("utf-8", "replace"))

    def send_raw(self, text):
        self.proc.stdin.write(text.encode("utf-8"))
        self.proc.stdin.flush()

    def send(self, obj):
        self.send_raw(json.dumps(obj, ensure_ascii=False) + "\n")

    def read(self, timeout=TIMEOUT):
        try:
            line = self._lines.get(timeout=timeout)
        except queue.Empty:
            raise TimeoutError("no response from mcp_server.py within %.0fs; stderr=%s"
                               % (timeout, "".join(self._stderr)[-800:]))
        return json.loads(line.decode("utf-8"))

    def request(self, mid, method, params=None):
        msg = {"jsonrpc": "2.0", "id": mid, "method": method}
        if params is not None:
            msg["params"] = params
        self.send(msg)
        resp = self.read()
        if resp.get("id") != mid:
            raise AssertionError("response id %r != request id %r" % (resp.get("id"), mid))
        if resp.get("jsonrpc") != "2.0":
            raise AssertionError("response is not JSON-RPC 2.0: %r" % (resp,))
        return msg, resp

    def notify(self, method, params=None):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.send(msg)
        return msg

    def close(self):
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        try:
            code = self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            code = self.proc.wait(timeout=5)
        return code

    def stderr_text(self):
        return "".join(self._stderr)


def payload_of(result):
    """Parse the JSON payload from a tools/call result's text content blocks."""
    blocks = result.get("content") or []
    for b in reversed(blocks):
        if b.get("type") == "text":
            try:
                return json.loads(b["text"])
            except Exception:
                continue
    raise AssertionError("no JSON payload in tool result: %r" % (result,))


def main(argv=None):
    ap = argparse.ArgumentParser(description="End-to-end stdio test for the MandateBench MCP server.")
    ap.add_argument("--server", default=os.path.join(HERE, "mcp_server.py"))
    ap.add_argument("--tasks", default=None, help="optional task JSONL passed through as --tasks")
    ap.add_argument("--transcript", default=None, help="write the full request/response transcript (JSON) here")
    args = ap.parse_args(argv)

    extra = ["--tasks", args.tasks] if args.tasks else []
    client = StdioClient(args.server, extra)
    steps = []
    checks = {"n": 0}

    def check(cond, msg):
        if not cond:
            raise AssertionError(msg)
        checks["n"] += 1

    def record(step, request, response):
        steps.append({"step": step, "request": request, "response": response})

    try:
        # 1. initialize ---------------------------------------------------- #
        req, resp = client.request(1, "initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "mandatebench-test", "version": "0.1.0"},
        })
        record("initialize", req, resp)
        r = resp["result"]
        check(r["protocolVersion"] == "2024-11-05", "initialize: protocolVersion 2024-11-05")
        check("tools" in r["capabilities"], "initialize: tools capability advertised")
        check(r["serverInfo"]["name"] == "mandatebench-mcp", "initialize: serverInfo.name")
        print("PASS  initialize          -> protocol %s, server %s %s"
              % (r["protocolVersion"], r["serverInfo"]["name"], r["serverInfo"]["version"]))

        # 2. notifications/initialized (no response) ----------------------- #
        n = client.notify("notifications/initialized")
        steps.append({"step": "notifications/initialized", "request": n, "response": None})

        # 3. ping ---------------------------------------------------------- #
        req, resp = client.request(2, "ping")
        record("ping", req, resp)
        check(resp["result"] == {}, "ping returns {}")

        # 4. tools/list ---------------------------------------------------- #
        req, resp = client.request(3, "tools/list", {})
        record("tools/list", req, resp)
        tools = resp["result"]["tools"]
        names = [t["name"] for t in tools]
        check(names == ["list_tasks", "get_task", "grade_submission"], "tools/list: 3 expected tools")
        for t in tools:
            check(t["inputSchema"]["type"] == "object" and t["description"], "tools/list: schema for %s" % t["name"])
        print("PASS  tools/list          -> %s" % ", ".join(names))

        # 5. tools/call list_tasks ----------------------------------------- #
        req, resp = client.request(4, "tools/call", {"name": "list_tasks", "arguments": {}})
        record("tools/call list_tasks", req, resp)
        check(resp["result"]["isError"] is False, "list_tasks: isError false")
        p = payload_of(resp["result"])
        check(p["total_tasks"] == 15 and p["returned"] == 15, "list_tasks: 15 tasks")
        check(len(p["categories"]) == 9, "list_tasks: 9 trap families")
        check(all(t["id"].startswith("MB-Q3-2026-") for t in p["tasks"]), "list_tasks: ids")
        print("PASS  tools/call list_tasks -> %d tasks, %d trap families" % (p["returned"], len(p["categories"])))

        # 6. tools/call get_task (answer withheld) ------------------------- #
        req, resp = client.request(5, "tools/call", {"name": "get_task", "arguments": {"task_id": "MB-Q3-2026-002"}})
        record("tools/call get_task (withheld)", req, resp)
        p = payload_of(resp["result"])
        check(p["id"] == "MB-Q3-2026-002", "get_task: id")
        check(p["answer_visibility"]["answer_included"] is False, "get_task: answer withheld by default")
        check("answer" not in p and "evidence" not in p, "get_task: no answer/evidence in withheld response")
        check(p["grading"]["answer_type"] == "number" and p["grading"]["unit"] == "usd", "get_task: grading criteria")
        check(p["source"]["accession"] == "0001193125-26-463399", "get_task: EDGAR source")
        print("PASS  tools/call get_task  -> answer_included=%s, source %s"
              % (p["answer_visibility"]["answer_included"], p["source"]["accession"]))

        # 7. tools/call get_task (reveal_answer) --------------------------- #
        req, resp = client.request(6, "tools/call",
                                   {"name": "get_task", "arguments": {"task_id": "MB-Q3-2026-002", "reveal_answer": True}})
        record("tools/call get_task (reveal)", req, resp)
        p = payload_of(resp["result"])
        check(p["answer_visibility"]["answer_included"] is True and p["answer"] == 36374651401, "get_task reveal: answer")
        check(p["distractors"] and p["evidence"], "get_task reveal: evidence + distractors")

        # 8. tools/call grade_submission — perfect JSONL -------------------- #
        with open(os.path.join(HERE, "predictions_perfect.jsonl"), "r", encoding="utf-8") as fh:
            perfect_text = fh.read()
        req, resp = client.request(7, "tools/call",
                                   {"name": "grade_submission", "arguments": {"submission": perfect_text}})
        record("tools/call grade_submission (perfect JSONL)", req, resp)
        check(resp["result"]["isError"] is False, "grade_submission: isError false")
        text_block = resp["result"]["content"][0]["text"]
        check("SCORE 15/15 = 100.0%  ->  PASS (exit 0)" in text_block, "grade_submission: text report line")
        p = payload_of(resp["result"])
        check(p["passed"] == 15 and p["score_pct"] == 100.0 and p["result"] == "PASS", "grade_submission: 15/15 PASS")
        print("PASS  tools/call grade_submission (perfect) -> %d/%d = %.1f%% %s (exit %d)"
              % (p["passed"], p["total"], p["score_pct"], p["result"], p["exit_code"]))

        # 9. tools/call grade_submission — buggy JSONL ---------------------- #
        with open(os.path.join(HERE, "predictions_buggy_llm.jsonl"), "r", encoding="utf-8") as fh:
            buggy_text = fh.read()
        req, resp = client.request(8, "tools/call",
                                   {"name": "grade_submission", "arguments": {"submission": buggy_text}})
        record("tools/call grade_submission (buggy JSONL)", req, resp)
        p = payload_of(resp["result"])
        check(p["passed"] == 5 and p["failed"] == 10 and p["result"] == "FAIL" and p["exit_code"] == 1,
              "grade_submission: buggy 5/15 FAIL")
        row001 = [r for r in p["tasks"] if r["id"] == "MB-Q3-2026-001"][0]
        check(row001["matched_distractor"]["value"] == 68.5, "grade_submission: distractor 68.5 named")
        print("PASS  tools/call grade_submission (buggy)   -> %d/%d = %.1f%% %s; 001 matched distractor %s"
              % (p["passed"], p["total"], p["score_pct"], p["result"], row001["matched_distractor"]["value"]))

        # 10. tools/call grade_submission — JSON object mapping ------------- #
        req, resp = client.request(9, "tools/call", {"name": "grade_submission", "arguments": {
            "submission": {"MB-Q3-2026-001": "71.54%", "MB-Q3-2026-004": "92343E102", "MB-Q3-2026-014": True}}})
        record("tools/call grade_submission (object, partial)", req, resp)
        p = payload_of(resp["result"])
        check(p["passed"] == 2 and p["missed"] == 12, "grade_submission: object submission 2 pass, 12 missing")
        check(p["coverage"].startswith("partial"), "grade_submission: coverage note")
        print("PASS  tools/call grade_submission (object)  -> %d passed, %d missing (partial = MISSING)" % (p["passed"], p["missed"]))

        # 11. single task_id + answer ---------------------------------------- #
        req, resp = client.request(10, "tools/call", {"name": "grade_submission", "arguments": {
            "task_id": "MB-Q3-2026-013", "answer": 47, "fail_under": 5}})
        record("tools/call grade_submission (single, fail_under 5)", req, resp)
        p = payload_of(resp["result"])
        check(p["passed"] == 1 and p["result"] == "PASS", "grade_submission: single answer, fail_under 5 -> PASS")

        # 12. plain-text lines ---------------------------------------------- #
        req, resp = client.request(11, "tools/call", {"name": "grade_submission", "arguments": {
            "submission": "MB-Q3-2026-008: false\nMB-Q3-2026-014: Yes\n"}})
        record("tools/call grade_submission (plain lines)", req, resp)
        p = payload_of(resp["result"])
        row014 = [r for r in p["tasks"] if r["id"] == "MB-Q3-2026-014"][0]
        check(p["passed"] == 1 and p["missed"] == 13 and row014["status"] == "FAIL",
              "grade_submission: plain lines parsed")

        # 13. error paths ---------------------------------------------------- #
        req, resp = client.request(12, "tools/call", {"name": "no_such_tool", "arguments": {}})
        record("tools/call unknown tool", req, resp)
        check(resp.get("error", {}).get("code") == -32602, "unknown tool -> JSON-RPC -32602")

        req, resp = client.request(13, "tools/call", {"name": "get_task", "arguments": {"task_id": "MB-Q3-9999"}})
        record("tools/call get_task unknown id", req, resp)
        check(resp["result"]["isError"] is True, "unknown task_id -> isError true")

        req, resp = client.request(14, "tools/call", {"name": "grade_submission", "arguments": {"submission": "{not json"}})
        record("tools/call grade_submission bad input", req, resp)
        check(resp["result"]["isError"] is True, "malformed submission -> isError true")

        req, resp = client.request(15, "no/such/method")
        record("unknown method", req, resp)
        check(resp.get("error", {}).get("code") == -32601, "unknown method -> JSON-RPC -32601")

        # 14. notification gets no reply; next response is for id 16 --------- #
        client.notify("notifications/cancelled", {"requestId": 999, "reason": "test"})
        req, resp = client.request(16, "ping")
        record("notification ignored + ping", req, resp)
        check(resp["id"] == 16 and resp["result"] == {}, "notification produced no reply")

        # 15. malformed JSON line -> -32700, server survives ---------------- #
        client.send_raw("{this is not json\n")
        err = client.read()
        steps.append({"step": "raw invalid JSON line", "request": "{this is not json\n", "response": err})
        check(err.get("error", {}).get("code") == -32700, "invalid JSON -> -32700 parse error")
        req, resp = client.request(17, "ping")
        check(resp["result"] == {}, "server still responds after parse error")
        print("PASS  error paths          -> -32602 unknown tool, isError on bad args, -32601, -32700, survives")

        # 16. shutdown ------------------------------------------------------ #
        code = client.close()
        steps.append({"step": "shutdown (stdin close)", "request": None, "response": {"exit_code": code}})
        check(code == 0, "server exits 0 on stdin close (got %r)" % code)
        print("PASS  shutdown             -> exit code %d" % code)

        print("MCP STDIO TEST OK - %d assertions, %d steps" % (checks["n"], len(steps)))
        result = "PASS"
    except Exception as exc:  # noqa: BLE001
        print("MCP STDIO TEST FAILED - %s" % exc, file=sys.stderr)
        if client.stderr_text():
            print("server stderr:\n%s" % client.stderr_text()[-2000:], file=sys.stderr)
        try:
            client.close()
        except Exception:
            pass
        result = "FAIL"
        if args.transcript:
            with open(args.transcript, "w", encoding="utf-8") as fh:
                json.dump({"result": result, "error": str(exc), "steps": steps}, fh, ensure_ascii=False, indent=2)
        return 1

    if args.transcript:
        doc = {
            "result": result,
            "assertions": checks["n"],
            "steps": len(steps),
            "run_at_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "python": sys.version.split()[0],
            "command": "python3 test_mcp.py",
            "transport": "stdio (newline-delimited JSON-RPC 2.0, MCP 2024-11-05)",
            "transcript": steps,
        }
        with open(args.transcript, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, ensure_ascii=False, indent=2)
        print("transcript written: %s" % os.path.basename(args.transcript))
    return 0


if __name__ == "__main__":
    sys.exit(main())
