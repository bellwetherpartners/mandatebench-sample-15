#!/usr/bin/env python3
"""MandateBench MCP server — stdio JSON-RPC 2.0 (MCP 2024-11-05), stdlib only.

Exposes the free MandateBench Sample 15 (SEC Form 13F filing-agent tasks) and the
deterministic ``grade.py`` scorer to any MCP client as three tools:

    list_tasks       list the tasks and trap families (filterable)
    get_task         one task: question, EDGAR source, grading criteria
                     (ground-truth answer withheld unless reveal_answer=true)
    grade_submission score submitted answers with the real grade.py logic

No third-party packages, no API keys, no network. Python 3.8+.

USAGE
    python3 mcp_server.py                      # serve MCP over stdio (newline-delimited JSON-RPC)
    python3 mcp_server.py --tasks other.jsonl  # score a different task file (same schema)
    python3 mcp_server.py --selftest           # in-process protocol test
    python3 test_mcp.py                        # full stdio test over a real subprocess

CLIENT CONFIG (e.g. Claude Desktop / Cursor / any MCP client)
    {
      "mcpServers": {
        "mandatebench": {
          "command": "python3",
          "args": ["/absolute/path/to/mandatebench-sample-15/mcp_server.py"]
        }
      }
    }

LICENSE
    Code (this file, grade.py, test_mcp.py): MIT.
    Sample task data (sample_tasks_15.jsonl, *.jsonl): CC BY 4.0 — attribution "MandateBench".
    SEC EDGAR source filings: public domain.
    Terms: https://mandatebench.com/terms/
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
import traceback

SERVER_NAME = "mandatebench-mcp"
SERVER_VERSION = "0.1.0"
PROTOCOL_VERSION = "2024-11-05"
SAMPLE_FILE = "sample_tasks_15.jsonl"
DEFAULT_FAIL_UNDER = 100.0

HERE = os.path.dirname(os.path.abspath(__file__))

_MISSING = object()

# Short explanations of the trap families used by the Sample 15 (mirrors the README table).
TRAP_NOTES = {
    "issuer_aggregation": "A filing is a list of lines, not issuers: combine every information-table line of the same issuer before ranking or summing.",
    "cusip_parsing": "CUSIPs are 9-character strings: leading zeros and letters matter and a numeric cast corrupts them.",
    "weight_vs_shares": "Weight can rise while the share count falls: 'weight up' is not 'bought'.",
    "units_scale": "13F value columns can be reported in thousands or in dollars: check the filing's unit before scaling.",
    "option_lines": "Calls and puts are separate lines at the same CUSIP, valued at underlying market value.",
    "multi_line_issuer": "The same issuer and CUSIP can appear on several lines and must be summed.",
    "filing_date_vs_period": "Period of report is not the filing date; the 45-day deadline can land on a weekend.",
    "value_not_aum": "A 13F value total covers Section 13(f) securities only, not AUM.",
    "exact_dollar_vs_rounded": "A rounded display figure ($304.2B) is not the exact value reported in the filing.",
}

ANSWER_POLICY_SAMPLE = (
    "The free Sample 15 is public: each task's ground-truth answer is published under CC BY 4.0 "
    "in sample_tasks_15.jsonl and answers_sample_15.jsonl. An agent under test could look it up, so "
    "treat a score on the public sample as a sanity check, not a blind holdout. get_task withholds the "
    "answer, evidence and distractors by default; pass reveal_answer=true only for grader/reviewer use."
)
ANSWER_POLICY_OTHER = (
    "The ground-truth answer stays in the task file on this machine. get_task withholds the answer, "
    "evidence and distractors by default so an agent under test cannot read them; pass "
    "reveal_answer=true only for grader/reviewer use."
)


# --------------------------------------------------------------------------- #
# grade.py loader (the one and only scoring implementation)
# --------------------------------------------------------------------------- #

def _load_grader():
    path = os.path.join(HERE, "grade.py")
    spec = importlib.util.spec_from_file_location("mandatebench_grade", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("grade.py not found next to mcp_server.py: %s" % path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


GRADE = _load_grader()


class ToolArgError(ValueError):
    """Bad tool arguments — reported to the client as a tool result with isError=true."""


# --------------------------------------------------------------------------- #
# Tool schemas (MCP tools/list)
# --------------------------------------------------------------------------- #

TOOL_DEFS = [
    {
        "name": "list_tasks",
        "description": (
            "List the MandateBench SEC Form 13F evaluation tasks served by this MCP server "
            "(free Sample 15: MB-Q3-2026-001 to 015, 9 trap families) and their trap categories. "
            "Optional filters: trap, difficulty, answer_type. Returns id, trap, difficulty, "
            "answer_type, unit and question text for each task."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "trap": {
                    "type": "string",
                    "description": "Only return tasks in this trap family, e.g. issuer_aggregation, cusip_parsing, units_scale.",
                },
                "difficulty": {
                    "type": "string",
                    "enum": ["easy", "medium", "hard"],
                    "description": "Only return tasks of this difficulty.",
                },
                "answer_type": {
                    "type": "string",
                    "enum": ["number", "string", "boolean"],
                    "description": "Only return tasks with this answer type.",
                },
                "include_questions": {
                    "type": "boolean",
                    "default": True,
                    "description": "Include the full question text for each task (default true).",
                },
            },
        },
    },
    {
        "name": "get_task",
        "description": (
            "Get one MandateBench task by id: the full question, its SEC EDGAR source (filer, CIK, "
            "accession, index URL, information-table URL) and the grading criteria (answer_type, unit, "
            "tolerance, case sensitivity, expected answer format). The ground-truth answer, evidence "
            "and labelled distractors are WITHHELD by default so an agent under test cannot see them; "
            "the response states explicitly whether the answer is included. Pass reveal_answer=true "
            "(grader/reviewer use) to include answer, evidence and distractors."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {
                    "type": "string",
                    "description": "Task id, e.g. MB-Q3-2026-001.",
                },
                "reveal_answer": {
                    "type": "boolean",
                    "default": False,
                    "description": "Include the ground-truth answer, evidence and distractors (default false).",
                },
            },
            "required": ["task_id"],
        },
    },
    {
        "name": "grade_submission",
        "description": (
            "Grade submitted answers with the deterministic grade.py scorer (no LLM judge, no network). "
            "Accepts a JSON object mapping task id to answer ({\"MB-Q3-2026-001\": 71.54}), a JSON array "
            "of {\"id\",\"answer\"} objects, a JSONL string (one {\"id\",\"answer\"} per line), or a single "
            "task_id + answer. Returns score, pass/fail against fail_under, per-trap breakdown, and for "
            "each miss the labelled distractor it matched (the named mistake). Missing task ids count as MISSING."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "submission": {
                    "description": (
                        "The answers to grade: JSON object {task_id: answer}, array of {id, answer}, "
                        "JSONL text, or lines of 'MB-Q3-2026-001: 71.54'."
                    ),
                },
                "task_id": {
                    "type": "string",
                    "description": "Single-task mode: grade one answer (with 'answer') for this task id.",
                },
                "answer": {
                    "description": "Single-task mode: the answer for task_id (number, string or boolean).",
                },
                "fail_under": {
                    "type": "number",
                    "default": 100.0,
                    "description": "Minimum score in percent for result PASS (default 100.0).",
                },
                "include_expected": {
                    "type": "boolean",
                    "default": True,
                    "description": "Include the expected answer for each task in the JSON result (default true).",
                },
            },
        },
    },
]


# --------------------------------------------------------------------------- #
# Submission parsing + result formatting
# --------------------------------------------------------------------------- #

_LINE_RX = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:[:=,\t]|\s)\s*(.+)$")


def _answer_from_item(item, where):
    if isinstance(item, dict):
        tid = item.get("id", item.get("task_id", item.get("task")))
        if tid is None:
            raise ToolArgError("%s: prediction needs 'id' (or 'task_id')" % where)
        if "answer" in item:
            ans = item["answer"]
        elif "prediction" in item:
            ans = item["prediction"]
        elif "response" in item:
            ans = item["response"]
        else:
            raise ToolArgError("%s: prediction needs 'answer' (or 'prediction')" % where)
        return str(tid), ans
    if isinstance(item, (list, tuple)) and len(item) == 2:
        return str(item[0]), item[1]
    raise ToolArgError("%s: expected {\"id\",\"answer\"} object or [id, answer] pair" % where)


def parse_submission(submission, task_id=None, answer=_MISSING):
    """Turn any accepted submission form into (preds dict, duplicate ids list)."""
    preds = {}
    duplicates = []

    def put(tid, ans):
        if tid in preds:
            duplicates.append(tid)
        preds[tid] = ans

    if task_id is not None:
        if answer is _MISSING:
            raise ToolArgError("task_id was given without 'answer'")
        put(str(task_id).strip(), answer)
        return preds, duplicates

    if submission is None:
        raise ToolArgError("'submission' is required (or use task_id + answer for one task)")

    obj = submission
    if isinstance(obj, str):
        s = obj.strip()
        if not s:
            raise ToolArgError("'submission' is empty")
        try:
            obj = json.loads(s)
        except json.JSONDecodeError:
            items = []
            for lineno, line in enumerate(s.splitlines(), 1):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                try:
                    items.append(json.loads(line))
                    continue
                except json.JSONDecodeError:
                    pass
                m = _LINE_RX.match(line)
                if not m:
                    raise ToolArgError(
                        "submission line %d is neither JSON nor 'TASK_ID: answer': %r" % (lineno, line[:80])
                    )
                items.append({"id": m.group(1), "answer": m.group(2)})
            obj = items

    if isinstance(obj, dict):
        if ("id" in obj or "task_id" in obj) and ("answer" in obj or "prediction" in obj or "response" in obj):
            tid, ans = _answer_from_item(obj, "submission")
            put(tid, ans)
            return preds, duplicates
        for k, v in obj.items():
            if isinstance(v, dict) and ("answer" in v or "prediction" in v or "response" in v):
                v = v.get("answer", v.get("prediction", v.get("response")))
            put(str(k).strip(), v)
        return preds, duplicates

    if isinstance(obj, list):
        for i, item in enumerate(obj, 1):
            tid, ans = _answer_from_item(item, "submission item %d" % i)
            put(tid.strip(), ans)
        return preds, duplicates

    raise ToolArgError("submission must be a JSON object, a JSON array, or JSONL text")


def _compact_report(rep, include_expected):
    rows = []
    for r in rep["tasks"]:
        row = {
            "id": r["id"],
            "trap": r["trap"],
            "status": r["status"],
            "predicted": r.get("predicted"),
        }
        if include_expected:
            row["expected"] = r["expected"]
        if r["status"] != "PASS" and r.get("parsed") is not None:
            row["parsed"] = r["parsed"]
        if r.get("matched_distractor"):
            row["matched_distractor"] = r["matched_distractor"]
        if r["status"] == "MISSING":
            row["note"] = "no answer submitted for this task id"
        rows.append(row)
    return {
        "tool": rep["tool"],
        "version": rep["version"],
        "total": rep["total"],
        "passed": rep["passed"],
        "failed": rep["failed"],
        "missed": rep["missed"],
        "score_pct": rep["score_pct"],
        "fail_under": rep["fail_under"],
        "result": rep["result"],
        "exit_code": rep["exit_code"],
        "expected_included": bool(include_expected),
        "by_trap": rep["by_trap"],
        "tasks": rows,
    }


def _format_rule(task):
    if task.answer_type == "number":
        if task.tolerance:
            tol = "absolute tolerance %s" % ("%g" % task.tolerance)
        else:
            tol = "exact match (tolerance 0)"
        return "number, " + tol + "; numeric strings are normalised (percent, $ and commas, 'billion'/'B', '(150,000)' = negative)."
    if task.answer_type == "boolean":
        return "boolean: true/false (also yes/no, t/f, 1/0)."
    if task.case_sensitive:
        return "string, case-sensitive: trimmed and compared exactly as filed."
    return "string: whitespace-trimmed, case-insensitive."


def _format_hint(task):
    unit = (task.unit or "").lower()
    if task.answer_type == "boolean":
        return "Answer true or false."
    if unit == "percent":
        return "Report in percent, in percentage points, to the precision the question asks (71.54 means 71.54%)."
    if unit == "usd":
        return "Report US dollars as a number (36374651401) or a formatted string (\"$36,374,651,401\")."
    if unit == "shares":
        return "Report the share count as a number; a negative number means shares were trimmed."
    if unit == "cusip":
        return "Answer with the 9-character CUSIP exactly as filed (letters and leading zeros matter)."
    if unit == "days":
        return "Report the number of calendar days as an integer."
    if unit == "lines":
        return "Report the count of information-table line entries as an integer."
    return ""


# --------------------------------------------------------------------------- #
# Server
# --------------------------------------------------------------------------- #

class MandateBenchServer:
    def __init__(self, tasks_path):
        self.tasks_path = os.path.abspath(tasks_path)
        self.tasks = GRADE.load_tasks(self.tasks_path)
        self.by_id = {t.id: t for t in self.tasks}
        self.is_sample = os.path.basename(self.tasks_path) == SAMPLE_FILE
        self.handlers = {
            "list_tasks": self.tool_list_tasks,
            "get_task": self.tool_get_task,
            "grade_submission": self.tool_grade_submission,
        }

    # ----- tools -----

    def tool_list_tasks(self, args):
        trap = args.get("trap")
        difficulty = args.get("difficulty")
        answer_type = args.get("answer_type")
        include_questions = args.get("include_questions", True)
        if trap is not None and not isinstance(trap, str):
            raise ToolArgError("'trap' must be a string")
        if difficulty is not None and not isinstance(difficulty, str):
            raise ToolArgError("'difficulty' must be a string")
        if answer_type is not None and not isinstance(answer_type, str):
            raise ToolArgError("'answer_type' must be a string")
        if not isinstance(include_questions, bool):
            raise ToolArgError("'include_questions' must be a boolean")

        cats = {}
        for t in self.tasks:
            cats[t.trap] = cats.get(t.trap, 0) + 1

        sel = []
        for t in self.tasks:
            if trap and t.trap != trap:
                continue
            if difficulty and str(t.raw.get("difficulty", "")) != difficulty:
                continue
            if answer_type and t.answer_type != answer_type:
                continue
            row = {
                "id": t.id,
                "trap": t.trap,
                "difficulty": t.raw.get("difficulty", ""),
                "answer_type": t.answer_type,
                "unit": t.unit,
            }
            if include_questions:
                row["question"] = t.question
            row["answer_available"] = True
            row["answer_included"] = False
            sel.append(row)

        filters = {}
        if trap:
            filters["trap"] = trap
        if difficulty:
            filters["difficulty"] = difficulty
        if answer_type:
            filters["answer_type"] = answer_type

        payload = {
            "benchmark": "MandateBench — Sample 15 · SEC Form 13F filing-agent grader",
            "dataset_file": os.path.basename(self.tasks_path),
            "total_tasks": len(self.tasks),
            "returned": len(sel),
            "filters": filters,
            "available_traps": sorted(cats),
            "categories": [
                {"trap": k, "count": cats[k], "description": TRAP_NOTES.get(k, "")}
                for k in sorted(cats)
            ],
            "tasks": sel,
            "answer_policy": ANSWER_POLICY_SAMPLE if self.is_sample else ANSWER_POLICY_OTHER,
        }
        return self._json_result(payload)

    def tool_get_task(self, args):
        tid = args.get("task_id", args.get("id"))
        reveal = args.get("reveal_answer", False)
        if not isinstance(tid, str) or not tid.strip():
            raise ToolArgError("'task_id' is required (e.g. MB-Q3-2026-001)")
        if not isinstance(reveal, bool):
            raise ToolArgError("'reveal_answer' must be a boolean")
        task = self.by_id.get(tid.strip())
        if task is None:
            known = ", ".join(t.id for t in self.tasks)
            raise ToolArgError("unknown task_id %r. Known ids on this server: %s" % (tid, known))

        if reveal:
            visibility = {
                "answer_included": True,
                "answer_available": True,
                "answer_source": (
                    "public sample (CC BY 4.0): sample_tasks_15.jsonl / answers_sample_15.jsonl"
                    if self.is_sample else "task file on this server (revealed on request)"
                ),
                "note": "Revealed because reveal_answer=true was passed. Do not show this to an agent under test.",
            }
        else:
            visibility = {
                "answer_included": False,
                "answer_available": True,
                "answer_source": (
                    "public sample (CC BY 4.0): the ground truth is published in sample_tasks_15.jsonl and answers_sample_15.jsonl"
                    if self.is_sample else "task file on this server (withheld)"
                ),
                "note": (
                    "Withheld so the agent under test answers from the filing, not from the task file. "
                    "Call get_task with reveal_answer=true for grader/reviewer use."
                ),
            }

        payload = {
            "id": task.id,
            "trap": task.trap,
            "difficulty": task.raw.get("difficulty", ""),
            "question": task.question,
            "grading": {
                "answer_type": task.answer_type,
                "unit": task.unit,
                "tolerance": task.tolerance,
                "case_sensitive": task.case_sensitive,
                "rule": _format_rule(task),
                "answer_hint": _format_hint(task),
            },
            "source": task.source,
            "answer_visibility": visibility,
        }
        if reveal:
            payload["answer"] = task.answer
            payload["evidence"] = task.evidence
            payload["distractors"] = task.distractors
        return self._json_result(payload)

    def tool_grade_submission(self, args):
        fail_under = args.get("fail_under", DEFAULT_FAIL_UNDER)
        include_expected = args.get("include_expected", True)
        if isinstance(fail_under, bool) or not isinstance(fail_under, (int, float)):
            raise ToolArgError("'fail_under' must be a number between 0 and 100")
        if not (0 <= float(fail_under) <= 100):
            raise ToolArgError("'fail_under' must be between 0 and 100")
        if not isinstance(include_expected, bool):
            raise ToolArgError("'include_expected' must be a boolean")

        preds, duplicates = parse_submission(
            args.get("submission"), task_id=args.get("task_id"), answer=args.get("answer", _MISSING)
        )
        if not preds:
            raise ToolArgError("no answers found in the submission")

        report = GRADE.grade(self.tasks, preds, fail_under=float(fail_under))

        warnings = []
        if duplicates:
            warnings.append(
                "duplicate ids in submission (last one wins): %s" % ", ".join(sorted(set(duplicates)))
            )
        extra = sorted(set(preds) - set(self.by_id))
        if extra:
            warnings.append(
                "ignored %d id(s) not in the task file: %s" % (len(extra), ", ".join(extra[:10]))
            )
        compact = _compact_report(report, include_expected)
        compact["submitted"] = len(preds)
        if warnings:
            compact["warnings"] = warnings

        text_report = GRADE.render_text(
            report,
            tasks_path=os.path.basename(self.tasks_path),
            preds_path="submission (mcp grade_submission)",
            warnings=warnings,
            verbose=False,
        )
        coverage = {
            "coverage": "partial: %d of %d task ids submitted; the rest count as MISSING" % (len(preds), len(self.tasks))
            if len(preds) < len(self.tasks) else "full: all %d task ids submitted" % len(self.tasks)
        }
        compact.update(coverage)
        text_report += "\ncoverage: %s" % coverage["coverage"]

        return {
            "content": [
                {"type": "text", "text": text_report},
                {"type": "text", "text": json.dumps(compact, ensure_ascii=False, indent=2)},
            ],
            "isError": False,
        }

    # ----- result helpers -----

    @staticmethod
    def _json_result(payload):
        return {
            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
            "isError": False,
        }

    @staticmethod
    def _error_result(message):
        return {
            "content": [{"type": "text", "text": "Error: %s" % message}],
            "isError": True,
        }

    # ----- JSON-RPC -----

    def _initialize(self, params):
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {
                "name": SERVER_NAME,
                "title": "MandateBench — SEC Form 13F filing-agent grader",
                "version": SERVER_VERSION,
            },
            "instructions": (
                "MandateBench is a deterministic SEC Form 13F filing-agent grader (no LLM judge, no network). "
                "Call list_tasks to see the tasks and trap families, get_task for one question with its EDGAR "
                "source and grading rules (the answer is withheld unless reveal_answer=true), and "
                "grade_submission to score answers with grade.py. Sample 15 is the free CC BY 4.0 subset; "
                "the 120-task Q3 2026 Full Pack ($299) is separate. Engineering evaluation data only — "
                "not investment advice; not affiliated with the SEC."
            ),
        }

    def handle(self, msg):
        """Handle one JSON-RPC message. Returns a response dict, a list (batch) or None."""
        if isinstance(msg, list):
            if not msg:
                return _rpc_error(None, -32600, "Invalid Request: empty batch")
            out = []
            for item in msg:
                resp = self.handle(item)
                if resp is not None:
                    out.append(resp)
            return out or None
        if not isinstance(msg, dict):
            return _rpc_error(None, -32600, "Invalid Request")

        if "method" not in msg:
            if "id" in msg:
                return _rpc_error(msg.get("id"), -32600, "Invalid Request: missing method")
            return None  # a response from the client — ignore
        method = msg.get("method")
        is_notification = "id" not in msg
        if is_notification:
            # notifications/initialized, notifications/cancelled, ... never get a reply
            return None
        mid = msg.get("id")
        params = msg.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return _rpc_error(mid, -32602, "Invalid params: params must be an object")

        if method == "initialize":
            return _rpc_result(mid, self._initialize(params))
        if method == "ping":
            return _rpc_result(mid, {})
        if method == "tools/list":
            return _rpc_result(mid, {"tools": TOOL_DEFS})
        if method == "tools/call":
            name = params.get("name")
            arguments = params.get("arguments")
            if arguments is None:
                arguments = {}
            if not isinstance(name, str) or name not in self.handlers:
                return _rpc_error(mid, -32602, "Unknown tool: %s" % (name,))
            if not isinstance(arguments, dict):
                return _rpc_error(mid, -32602, "Invalid params: arguments must be an object")
            try:
                result = self.handlers[name](arguments)
            except ToolArgError as exc:
                result = self._error_result(str(exc))
            except Exception as exc:  # noqa: BLE001 — a tool failure must not kill the server
                traceback.print_exc(file=sys.stderr)
                result = self._error_result("internal error: %s" % exc)
            return _rpc_result(mid, result)
        return _rpc_error(mid, -32601, "Method not found: %s" % (method,))

    # ----- stdio transport -----

    def serve(self, inp=None, out=None):
        inp = inp if inp is not None else sys.stdin.buffer
        out = out if out is not None else sys.stdout.buffer
        framing = "newline"
        while True:
            raw, framing = _read_message(inp)
            if raw is None:
                break
            if not raw.strip():
                continue
            try:
                msg = json.loads(raw.decode("utf-8-sig"))
            except Exception as exc:  # noqa: BLE001
                _write_message(out, _rpc_error(None, -32700, "Parse error: %s" % exc), framing)
                continue
            resp = self.handle(msg)
            if resp is not None:
                _write_message(out, resp, framing)
        return 0


# --------------------------------------------------------------------------- #
# JSON-RPC + framing helpers
# --------------------------------------------------------------------------- #

def _rpc_result(mid, result):
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _rpc_error(mid, code, message):
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def _read_message(stream):
    """Read one message from a binary stream.

    MCP stdio transport (2024-11-05): newline-delimited JSON, no embedded newlines.
    LSP-style ``Content-Length`` framing is also accepted for older clients.
    Returns (bytes or None, framing mode).
    """
    line = stream.readline()
    while line and line.strip() == b"":
        line = stream.readline()
    if not line:
        return None, "newline"
    if line.lower().startswith(b"content-length:"):
        try:
            length = int(line.split(b":", 1)[1].strip())
        except ValueError:
            return b"", "lsp"
        while True:  # skip remaining headers up to the blank line
            h = stream.readline()
            if not h or h.strip() == b"":
                break
        return stream.read(length), "lsp"
    return line, "newline"


def _write_message(out, obj, framing="newline"):
    body = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if framing == "lsp":
        out.write(b"Content-Length: " + str(len(body)).encode("ascii") + b"\r\n\r\n" + body)
    else:
        out.write(body + b"\n")
    out.flush()


# --------------------------------------------------------------------------- #
# In-process self-test (python3 mcp_server.py --selftest)
# --------------------------------------------------------------------------- #

def _payload_of(result):
    blocks = result.get("content") or []
    for b in reversed(blocks):
        if b.get("type") == "text":
            try:
                return json.loads(b["text"])
            except Exception:
                continue
    return None


def selftest(tasks_path):
    ok = 0

    def check(cond, msg):
        nonlocal ok
        if not cond:
            raise AssertionError("mcp selftest failed: " + msg)
        ok += 1

    srv = MandateBenchServer(tasks_path)

    init = srv.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                       "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                                  "clientInfo": {"name": "selftest", "version": "0"}}})
    check(init["result"]["protocolVersion"] == PROTOCOL_VERSION, "initialize protocolVersion")
    check("tools" in init["result"]["capabilities"], "initialize advertises tools")
    check(init["result"]["serverInfo"]["name"] == SERVER_NAME, "initialize serverInfo")

    check(srv.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None,
          "notifications/initialized gets no response")

    listed = srv.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    names = [t["name"] for t in listed["result"]["tools"]]
    check(names == ["list_tasks", "get_task", "grade_submission"], "tools/list has 3 tools")
    for t in listed["result"]["tools"]:
        check(t["inputSchema"]["type"] == "object" and t.get("description"), "tool schema for %s" % t["name"])

    lt = srv.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                     "params": {"name": "list_tasks", "arguments": {}}})
    p = _payload_of(lt["result"])
    check(p["total_tasks"] == 15 and p["returned"] == 15, "list_tasks returns 15 tasks")
    check(len(p["categories"]) == 9, "list_tasks groups 9 trap families")
    check(len(p["tasks"][0]["question"]) > 20, "list_tasks includes question text")
    lt2 = srv.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                      "params": {"name": "list_tasks", "arguments": {"trap": "option_lines"}}})
    check(_payload_of(lt2["result"])["returned"] == 2, "list_tasks trap filter")

    gt = srv.handle({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                     "params": {"name": "get_task", "arguments": {"task_id": "MB-Q3-2026-001"}}})
    g = _payload_of(gt["result"])
    check(g["answer_visibility"]["answer_included"] is False and "answer" not in g,
          "get_task withholds the answer by default")
    check(g["grading"]["answer_type"] == "number" and g["grading"]["unit"] == "percent", "get_task grading block")
    check(g["source"]["accession"] == "0001193125-26-463399", "get_task EDGAR source")
    gt2 = srv.handle({"jsonrpc": "2.0", "id": 6, "method": "tools/call",
                      "params": {"name": "get_task", "arguments": {"task_id": "MB-Q3-2026-001", "reveal_answer": True}}})
    g2 = _payload_of(gt2["result"])
    check(g2["answer_visibility"]["answer_included"] is True and g2["answer"] == 71.54, "get_task reveal_answer")

    perfect_path = os.path.join(HERE, "predictions_perfect.jsonl")
    perfect_text = open(perfect_path, "r", encoding="utf-8").read()
    gs = srv.handle({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                     "params": {"name": "grade_submission", "arguments": {"submission": perfect_text}}})
    check(gs["result"]["isError"] is False, "grade_submission perfect is not an error")
    rp = _payload_of(gs["result"])
    check(rp["passed"] == 15 and rp["score_pct"] == 100.0 and rp["result"] == "PASS", "grade_submission 15/15 PASS")

    buggy_path = os.path.join(HERE, "predictions_buggy_llm.jsonl")
    buggy_text = open(buggy_path, "r", encoding="utf-8").read()
    gb = srv.handle({"jsonrpc": "2.0", "id": 8, "method": "tools/call",
                     "params": {"name": "grade_submission", "arguments": {"submission": buggy_text}}})
    rb = _payload_of(gb["result"])
    check(rb["passed"] == 5 and rb["failed"] == 10 and rb["result"] == "FAIL" and rb["exit_code"] == 1,
          "grade_submission buggy 5/15 FAIL")
    row001 = [r for r in rb["tasks"] if r["id"] == "MB-Q3-2026-001"][0]
    check(row001["matched_distractor"]["value"] == 68.5, "grade_submission names the matched distractor")

    gsingle = srv.handle({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                          "params": {"name": "grade_submission",
                                     "arguments": {"task_id": "MB-Q3-2026-001", "answer": "71.54%"}}})
    rs = _payload_of(gsingle["result"])
    check(rs["passed"] == 1 and rs["missed"] == 14, "grade_submission single task_id + answer")

    gmap = srv.handle({"jsonrpc": "2.0", "id": 10, "method": "tools/call",
                       "params": {"name": "grade_submission",
                                  "arguments": {"submission": {"MB-Q3-2026-001": 71.54, "MB-Q3-2026-004": "92343e102"}}}})
    rm = _payload_of(gmap["result"])
    row4 = [r for r in rm["tasks"] if r["id"] == "MB-Q3-2026-004"][0]
    check(rm["passed"] == 1 and rm["missed"] == 13 and row4["status"] == "FAIL",
          "grade_submission dict submission + case-sensitive CUSIP")

    unk = srv.handle({"jsonrpc": "2.0", "id": 11, "method": "tools/call",
                      "params": {"name": "nope", "arguments": {}}})
    check(unk["error"]["code"] == -32602, "unknown tool is a JSON-RPC -32602 error")

    bad = srv.handle({"jsonrpc": "2.0", "id": 12, "method": "tools/call",
                      "params": {"name": "get_task", "arguments": {"task_id": "NOPE"}}})
    check(bad["result"]["isError"] is True, "unknown task_id is a tool error result")

    nm = srv.handle({"jsonrpc": "2.0", "id": 13, "method": "bogus/method"})
    check(nm["error"]["code"] == -32601, "unknown method is a JSON-RPC -32601 error")

    ping = srv.handle({"jsonrpc": "2.0", "id": 14, "method": "ping"})
    check(ping["result"] == {}, "ping returns {}")

    print("MCP SELFTEST OK - %d assertions" % ok)
    print("  server    : %s %s (MCP %s, stdio JSON-RPC 2.0)" % (SERVER_NAME, SERVER_VERSION, PROTOCOL_VERSION))
    print("  tools     : list_tasks, get_task, grade_submission")
    print("  tasks     : %d from %s" % (len(srv.tasks), os.path.basename(srv.tasks_path)))
    print("  perfect   : 15/15 PASS · buggy: 5/15 FAIL (distractors matched)")
    return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="mcp_server.py",
        description="MandateBench MCP server — stdio JSON-RPC 2.0 (MCP 2024-11-05), Python standard library only.",
    )
    ap.add_argument("--tasks", default=None,
                    help="task JSONL (default: sample_tasks_15.jsonl next to this file; env MANDATEBENCH_TASKS)")
    ap.add_argument("--selftest", action="store_true", help="run the in-process protocol self-test and exit")
    ap.add_argument("--version", action="version", version="%(prog)s " + SERVER_VERSION)
    args = ap.parse_args(argv)

    tasks_path = args.tasks or os.environ.get("MANDATEBENCH_TASKS") or os.path.join(HERE, SAMPLE_FILE)

    if args.selftest:
        if not os.path.exists(tasks_path):
            print("error: task file not found: %s" % tasks_path, file=sys.stderr)
            return 2
        try:
            return selftest(tasks_path)
        except AssertionError as exc:
            print("MCP SELFTEST FAILED - %s" % exc, file=sys.stderr)
            return 1

    if not os.path.exists(tasks_path):
        print("error: task file not found: %s" % tasks_path, file=sys.stderr)
        return 2
    try:
        server = MandateBenchServer(tasks_path)
    except Exception as exc:  # noqa: BLE001
        print("error: cannot load tasks: %s" % exc, file=sys.stderr)
        return 2
    return server.serve()


if __name__ == "__main__":
    sys.exit(main())
