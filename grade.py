#!/usr/bin/env python3
"""MandateBench — Filing-Agent Grader v0 (deterministic scorer).

Scores a JSONL predictions file against a MandateBench task file.
Standard library only. No API keys. No network. Deterministic.

USAGE
    python3 grade.py sample_tasks_15.jsonl predictions_perfect.jsonl
    python3 grade.py --tasks sample_tasks_15.jsonl --predictions my_agent.jsonl
    python3 grade.py --tasks sample_tasks_15.jsonl --predictions my_agent.jsonl --json
    python3 grade.py --tasks sample_tasks_15.jsonl --predictions my_agent.jsonl --fail-under 80
    python3 grade.py --list
    python3 grade.py --selftest

TASK FILE (JSONL, one object per line)
    {
      "id": "MB-Q3-2026-001",
      "trap": "issuer_aggregation",
      "question": "...",
      "answer_type": "number" | "string" | "boolean",
      "answer": <ground truth>,
      "tolerance": <number, absolute, default 0>,
      "unit": "usd" | "percent" | "shares" | "days" | "cusip" | ...,
      "distractors": [{"value": ..., "why": "..."}],
      "evidence": "...",
      "source": {...}
    }

PREDICTIONS FILE (JSONL, one object per line)
    {"id": "MB-Q3-2026-001", "answer": 71.54}
    Aliases accepted: "task_id" for "id", "prediction" for "answer".
    Extra fields (notes, latency, model, ...) are ignored.
    If a prediction id repeats, the LAST line wins.
    Predictions with unknown ids are ignored (and reported).

GRADING
    number  : numeric compare, absolute tolerance. Strings are normalised
              ("71.54%", "$304,196,581,325", "304.2 billion", "(150,000)"
              -> 304200000000, -150000, ...). Percent answers are in
              percentage points (71.54 means 71.54%).
    boolean : true / false (also yes/no, t/f, 1/0).
    string  : whitespace-stripped, case-insensitive unless "case_sensitive": true.

EXIT CODES
    0  score >= --fail-under (default 100.0)
    1  score <  --fail-under
    2  usage or I/O error
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, field

VERSION = "0.1.0"
TOOL = "mandatebench-grade"

DEFAULT_TASKS = "sample_tasks_15.jsonl"
DEFAULT_FAIL_UNDER = 100.0

# --------------------------------------------------------------------------- #
# Normalisation
# --------------------------------------------------------------------------- #

_MINUS_CHARS = "\u2212\u2013\u2014"  # unicode minus, en dash, em dash

_NUM_RX = re.compile(r"[-+]?\s*\d[\d,\s_]*(?:\.\d+)?")
_SUFFIX_RX = re.compile(r"^(billion|bil|bn|b|million|mil|mn|m|thousand|k)\b", re.IGNORECASE)
_FACTOR = {"b": 1e9, "bn": 1e9, "bil": 1e9, "billion": 1e9,
           "m": 1e6, "mn": 1e6, "mil": 1e6, "million": 1e6,
           "k": 1e3, "thousand": 1e3}

_TRUE_WORDS = {"true", "t", "yes", "y", "1"}
_FALSE_WORDS = {"false", "f", "no", "n", "0"}


def parse_number(value):
    """Best-effort numeric parse. Returns float or None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None
    s = value.strip()
    for ch in _MINUS_CHARS:
        s = s.replace(ch, "-")
    if not s:
        return None

    negative = False
    # Accounting-style parentheses: (150,000) == -150000
    if "(" in s and ")" in s:
        l, r = s.index("("), s.rindex(")")
        inner = s[l + 1:r].strip()
        if _NUM_RX.search(inner) and not _NUM_RX.search(s[:l] + s[r + 1:]):
            negative = True
            s = inner

    m = _NUM_RX.search(s)
    if not m:
        return None
    token = m.group(0)
    token = token.replace(" ", "").replace("_", "").replace(",", "")
    try:
        num = float(token)
    except ValueError:
        return None

    tail = s[m.end():].strip()
    factor = 1.0
    sm = _SUFFIX_RX.match(tail)
    if sm:
        factor = _FACTOR[sm.group(1).lower()]

    if negative or s.lstrip().startswith("-"):
        num = -abs(num)
    return num * factor


def parse_bool(value):
    """Returns True / False / None."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        s = value.strip().lower().strip(".!")
        if s in _TRUE_WORDS:
            return True
        if s in _FALSE_WORDS:
            return False
    return None


def parse_string(value):
    if value is None:
        return None
    if isinstance(value, str):
        s = value.strip()
        while len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'`":
            s = s[1:-1].strip()
        return s
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return None


# --------------------------------------------------------------------------- #
# Data
# --------------------------------------------------------------------------- #

@dataclass
class Task:
    id: str
    trap: str
    question: str
    answer_type: str
    answer: object
    tolerance: float = 0.0
    unit: str = ""
    distractors: list = field(default_factory=list)
    evidence: str = ""
    source: dict = field(default_factory=dict)
    case_sensitive: bool = False
    raw: dict = field(default_factory=dict)


def load_tasks(path):
    tasks = []
    seen = set()
    with open(path, "r", encoding="utf-8-sig") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError("%s:%d: invalid JSON (%s)" % (path, lineno, exc))
            if "id" not in obj or "answer" not in obj:
                raise ValueError("%s:%d: task needs 'id' and 'answer'" % (path, lineno))
            tid = str(obj["id"])
            if tid in seen:
                raise ValueError("%s:%d: duplicate task id %s" % (path, lineno, tid))
            seen.add(tid)
            atype = obj.get("answer_type")
            if atype is None:
                if isinstance(obj["answer"], bool):
                    atype = "boolean"
                elif isinstance(obj["answer"], (int, float)):
                    atype = "number"
                else:
                    atype = "string"
            if atype not in ("number", "string", "boolean"):
                raise ValueError("%s:%d: unknown answer_type %r" % (path, lineno, atype))
            tasks.append(Task(
                id=tid,
                trap=str(obj.get("trap", "uncategorised")),
                question=str(obj.get("question", "")),
                answer_type=atype,
                answer=obj["answer"],
                tolerance=float(obj.get("tolerance") or 0.0),
                unit=str(obj.get("unit", "")),
                distractors=list(obj.get("distractors") or []),
                evidence=str(obj.get("evidence", "")),
                source=dict(obj.get("source") or {}),
                case_sensitive=bool(obj.get("case_sensitive", False)),
                raw=obj,
            ))
    if not tasks:
        raise ValueError("%s: no tasks found" % path)
    return tasks


def load_predictions(path):
    """Returns (dict id -> raw answer, duplicates list, unknown count later)."""
    preds = {}
    duplicates = []
    n_lines = 0
    with open(path, "r", encoding="utf-8-sig") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError("%s:%d: invalid JSON (%s)" % (path, lineno, exc))
            if not isinstance(obj, dict):
                raise ValueError("%s:%d: prediction must be a JSON object" % (path, lineno))
            tid = obj.get("id", obj.get("task_id", obj.get("task")))
            if tid is None:
                raise ValueError("%s:%d: prediction needs 'id' (or 'task_id')" % (path, lineno))
            tid = str(tid)
            if tid in preds:
                duplicates.append(tid)
            ans = obj["answer"] if "answer" in obj else obj.get("prediction", obj.get("response"))
            preds[tid] = ans
            n_lines += 1
    return preds, duplicates, n_lines


# --------------------------------------------------------------------------- #
# Scoring
# --------------------------------------------------------------------------- #

def _as_expected(task, raw):
    """Convert a raw answer into the task's answer type. Returns (value, ok)."""
    if task.answer_type == "number":
        v = parse_number(raw)
        return v, v is not None
    if task.answer_type == "boolean":
        v = parse_bool(raw)
        return v, v is not None
    v = parse_string(raw)
    return v, v is not None


def _matches(task, expected_val, cand_val, tol):
    if cand_val is None:
        return False
    if task.answer_type == "number":
        return abs(float(cand_val) - float(expected_val)) <= tol + 1e-12
    if task.answer_type == "boolean":
        return bool(cand_val) == bool(expected_val)
    a, b = str(cand_val), str(expected_val)
    if task.case_sensitive:
        return a == b
    return a.casefold() == b.casefold()


def grade(tasks, preds, fail_under=DEFAULT_FAIL_UNDER):
    rows = []
    passed = 0
    missing = 0
    for task in tasks:
        exp_val, exp_ok = _as_expected(task, task.answer)
        if not exp_ok:
            raise ValueError("task %s: ground-truth answer does not parse as %s" % (task.id, task.answer_type))
        row = {
            "id": task.id, "trap": task.trap, "question": task.question,
            "answer_type": task.answer_type, "unit": task.unit,
            "expected": task.answer, "predicted": None,
            "status": "MISSING", "matched_distractor": None,
            "tolerance": task.tolerance,
        }
        if task.id not in preds:
            missing += 1
            rows.append(row)
            continue
        raw = preds[task.id]
        row["predicted"] = raw
        cand_val, cand_ok = _as_expected(task, raw)
        row["parsed"] = cand_val if cand_ok else None
        if cand_ok and _matches(task, exp_val, cand_val, task.tolerance):
            row["status"] = "PASS"
            passed += 1
        else:
            row["status"] = "FAIL"
            for d in task.distractors:
                dval, dok = _as_expected(task, d.get("value"))
                if dok and _matches(task, dval, cand_val, max(task.tolerance, 0.05) if task.answer_type == "number" else 0):
                    row["matched_distractor"] = {"value": d.get("value"), "why": d.get("why", "")}
                    break
        rows.append(row)

    total = len(tasks)
    failed = total - passed
    score = (100.0 * passed / total) if total else 0.0
    by_trap = {}
    for r in rows:
        t = by_trap.setdefault(r["trap"], {"passed": 0, "total": 0})
        t["total"] += 1
        if r["status"] == "PASS":
            t["passed"] += 1
    for t in by_trap.values():
        t["pct"] = round(100.0 * t["passed"] / t["total"], 1) if t["total"] else 0.0
        t["status"] = "PASS" if t["passed"] == t["total"] else "FAIL"

    result = "PASS" if score >= fail_under - 1e-9 else "FAIL"
    return {
        "tool": TOOL, "version": VERSION,
        "total": total, "passed": passed, "failed": failed, "missed": missing,
        "score_pct": round(score, 1), "fail_under": fail_under,
        "result": result, "exit_code": 0 if result == "PASS" else 1,
        "by_trap": by_trap, "tasks": rows,
    }


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #

def _fmt(v, atype=None):
    if v is None:
        return "-"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        if isinstance(v, float) and not v.is_integer():
            return ("%.6f" % v).rstrip("0").rstrip(".")
        return ("%d" % int(v)) if float(v).is_integer() else str(v)
    return str(v)


def _expected_str(row):
    s = _fmt(row["expected"])
    if row["answer_type"] == "number" and row["tolerance"]:
        s += " +/- %s" % _fmt(row["tolerance"])
    return s


def render_text(report, tasks_path="", preds_path="", warnings=None, verbose=False, tasks=None):
    out = []
    out.append("MandateBench \u00b7 Filing-Agent Grader v%s" % report["version"])
    out.append("tasks: %s | predictions: %s" % (tasks_path or "(memory)", preds_path or "(memory)"))
    out.append("")
    header = "%-3s %-15s %-7s %-24s %-22s %s" % ("#", "ID", "RESULT", "TRAP", "EXPECTED", "PREDICTED")
    out.append(header)
    out.append("-" * len(header))
    for i, r in enumerate(report["tasks"], 1):
        exp = _expected_str(r)
        got = _fmt(r["predicted"])
        if r["status"] == "MISSING":
            got = "(no prediction)"
        out.append("%-3d %-15s %-7s %-24s %-22s %s" % (i, r["id"], r["status"], r["trap"], exp, got))
        if r.get("matched_distractor"):
            md = r["matched_distractor"]
            out.append("    ! matched known trap answer %s : %s" % (_fmt(md["value"]), md["why"]))
        if verbose and r.get("question"):
            out.append("    Q: %s" % r["question"])
    out.append("")
    out.append("TRAP BREAKDOWN (worst first)")
    traps = sorted(report["by_trap"].items(), key=lambda kv: (kv[1]["pct"], kv[0]))
    for name, t in traps:
        bar = "#" * int(round(t["pct"] / 10.0))
        out.append("  %-24s %d/%d %6.1f%%  %-10s %s" % (name, t["passed"], t["total"], t["pct"], t["status"], bar))
    if warnings:
        out.append("")
        for w in warnings:
            out.append("note: %s" % w)
    out.append("")
    out.append("SCORE %d/%d = %.1f%%  ->  %s (exit %d)" % (
        report["passed"], report["total"], report["score_pct"], report["result"], report["exit_code"]))
    return "\n".join(out)


# --------------------------------------------------------------------------- #
# Self-test
# --------------------------------------------------------------------------- #

def _selftest():
    here = os.path.dirname(os.path.abspath(__file__))
    tasks_path = os.path.join(here, "sample_tasks_15.jsonl")
    perfect_path = os.path.join(here, "predictions_perfect.jsonl")
    buggy_path = os.path.join(here, "predictions_buggy_llm.jsonl")

    ok = 0

    def check(cond, msg):
        nonlocal ok
        if not cond:
            raise AssertionError("selftest failed: " + msg)
        ok += 1

    # --- parser unit checks ---
    check(parse_number("$304,196,581,325") == 304196581325, "dollar-comma parse")
    check(parse_number("71.54%") == 71.54, "percent parse")
    check(parse_number("(150,000)") == -150000, "accounting negative")
    check(parse_number("\u221225,640") == -25640, "unicode minus")
    check(parse_number("304.2 billion") == 304200000000, "billion suffix")
    check(parse_number("4.47B") == 4470000000, "B suffix")
    check(parse_number("not a number") is None, "non-number rejected")
    check(parse_number(True) is None, "bool is not a number")
    check(parse_bool("Yes") is True and parse_bool("false") is False and parse_bool("maybe") is None, "bool parse")
    check(parse_string(" `92343E102` ") == "92343E102", "string strip")

    # --- perfect file: 15/15, exit 0 ---
    tasks = load_tasks(tasks_path)
    check(len(tasks) == 15, "15 tasks")
    preds, dupes, n = load_predictions(perfect_path)
    check(len(preds) == 15 and not dupes, "perfect predictions load")
    rep = grade(tasks, preds)
    check(rep["result"] == "PASS" and rep["exit_code"] == 0, "perfect result PASS")
    check(rep["passed"] == 15 and rep["failed"] == 0 and rep["missed"] == 0,
          "perfect 15/15 (got %d/15)" % rep["passed"])

    # --- buggy LLM file: exactly 5 pass, 10 fail, exit 1, distractors matched ---
    bpreds, _, _ = load_predictions(buggy_path)
    brep = grade(tasks, bpreds)
    check(brep["result"] == "FAIL" and brep["exit_code"] == 1, "buggy result FAIL")
    check(brep["passed"] == 5 and brep["failed"] == 10,
          "buggy 5/15 (got %d/15)" % brep["passed"])
    by_id = {r["id"]: r for r in brep["tasks"]}
    check(by_id["MB-Q3-2026-001"]["status"] == "FAIL", "001 fails")
    check(by_id["MB-Q3-2026-001"]["matched_distractor"]["value"] == 68.5, "001 matches the 68.50 trap answer")
    check(by_id["MB-Q3-2026-006"]["status"] == "FAIL", "006 fails")
    check(by_id["MB-Q3-2026-006"]["matched_distractor"]["value"] == 150000, "006 matches the sign-flip distractor")
    check(by_id["MB-Q3-2026-011"]["matched_distractor"]["value"] == 42.51, "011 matches the call-line distractor")
    check(by_id["MB-Q3-2026-014"]["matched_distractor"]["value"] is True, "014 matches the boolean trap")
    check(by_id["MB-Q3-2026-004"]["status"] == "PASS", "004 passes (CUSIP, exact case)")
    t4 = [t for t in tasks if t.id == "MB-Q3-2026-004"][0]
    check(grade([t4], {"MB-Q3-2026-004": "92343e102"})["passed"] == 0, "004 lower-case CUSIP fails (case_sensitive)")

    # --- tolerance boundary ---
    t1 = [t for t in tasks if t.id == "MB-Q3-2026-001"][0]
    check(grade([t1], {"MB-Q3-2026-001": 71.56})["passed"] == 1, "tolerance upper bound inclusive")
    check(grade([t1], {"MB-Q3-2026-001": 71.57})["passed"] == 0, "tolerance upper bound exceeded fails")

    # --- missing + unknown + duplicate handling ---
    partial = {"MB-Q3-2026-001": 71.54, "UNKNOWN-ID": 1}
    grep = grade(tasks, partial)
    check(grep["passed"] == 1 and grep["missed"] == 14, "missing predictions counted as MISSING")
    check(load_predictions(perfect_path)[1] == [], "no duplicate ids in perfect file")
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as tf:
        tf.write(json.dumps({"id": "MB-Q3-2026-001", "answer": 1}) + "\n")
        tf.write(json.dumps({"id": "MB-Q3-2026-001", "answer": 71.54}) + "\n")
        tmp = tf.name
    try:
        wp, wd, _ = load_predictions(tmp)
        check(wd == ["MB-Q3-2026-001"] and wp["MB-Q3-2026-001"] == 71.54, "last duplicate wins")
    finally:
        os.unlink(tmp)

    # --- UTF-8 byte-order mark (written by Windows PowerShell 5.1 Out-File) ---
    with tempfile.NamedTemporaryFile("wb", suffix=".jsonl", delete=False) as tf:
        tf.write(b"\xef\xbb\xbf" + json.dumps({"id": "MB-Q3-2026-001", "answer": 71.54}).encode("utf-8") + b"\n")
        tmp = tf.name
    try:
        bom_preds, _, _ = load_predictions(tmp)
        check(bom_preds.get("MB-Q3-2026-001") == 71.54, "UTF-8 BOM file accepted")
    finally:
        os.unlink(tmp)

    # --- JSON report is serialisable and complete ---
    js = json.dumps(rep, ensure_ascii=False)
    check("\"by_trap\"" in js and "\"score_pct\"" in js, "json report keys")

    print("SELFTEST OK - %d assertions" % ok)
    print("  perfect file : %d/%d (%.1f%%) %s" % (rep["passed"], rep["total"], rep["score_pct"], rep["result"]))
    print("  buggy file   : %d/%d (%.1f%%) %s" % (brep["passed"], brep["total"], brep["score_pct"], brep["result"]))
    return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="grade.py",
        description="MandateBench - Filing-Agent Grader v0 (deterministic scorer).",
    )
    ap.add_argument("tasks_pos", nargs="?", help="task JSONL (default: %s)" % DEFAULT_TASKS)
    ap.add_argument("preds_pos", nargs="?", help="predictions JSONL")
    ap.add_argument("--tasks", dest="tasks_opt", help="task JSONL")
    ap.add_argument("--predictions", dest="preds_opt", help="predictions JSONL")
    ap.add_argument("--json", action="store_true", help="print the machine-readable report as JSON")
    ap.add_argument("--fail-under", type=float, default=DEFAULT_FAIL_UNDER,
                    help="minimum score in percent to exit 0 (default %.1f)" % DEFAULT_FAIL_UNDER)
    ap.add_argument("--list", action="store_true", help="list the tasks and exit")
    ap.add_argument("--verbose", action="store_true", help="print each question under its row")
    ap.add_argument("--selftest", action="store_true", help="run built-in self-tests and exit")
    ap.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = ap.parse_args(argv)

    here = os.path.dirname(os.path.abspath(__file__))

    if args.selftest:
        try:
            return _selftest()
        except AssertionError as exc:
            print("SELFTEST FAILED - %s" % exc, file=sys.stderr)
            return 1

    tasks_path = args.tasks_opt or args.tasks_pos
    preds_path = args.preds_opt or args.preds_pos

    if not tasks_path:
        tasks_path = os.path.join(here, DEFAULT_TASKS)
    if not os.path.exists(tasks_path):
        print("error: task file not found: %s" % tasks_path, file=sys.stderr)
        return 2

    try:
        tasks = load_tasks(tasks_path)
    except ValueError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2

    if args.list:
        for t in tasks:
            print("%-15s %-24s %-8s %s" % (t.id, t.trap, t.answer_type, t.question))
        return 0

    if not preds_path:
        ap.print_usage(sys.stderr)
        print("error: predictions JSONL is required (or use --selftest / --list)", file=sys.stderr)
        return 2
    if not os.path.exists(preds_path):
        print("error: predictions file not found: %s" % preds_path, file=sys.stderr)
        return 2

    try:
        preds, dupes, n_lines = load_predictions(preds_path)
    except ValueError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2

    warnings = []
    if dupes:
        warnings.append("duplicate prediction ids (last line wins): %s" % ", ".join(sorted(set(dupes))))
    known = {t.id for t in tasks}
    extra = sorted(set(preds) - known)
    if extra:
        warnings.append("ignored %d prediction id(s) not in the task file: %s" % (len(extra), ", ".join(extra[:10])))

    report = grade(tasks, preds, fail_under=args.fail_under)
    report["tasks_file"] = os.path.basename(tasks_path)
    report["predictions_file"] = os.path.basename(preds_path)
    report["prediction_lines"] = n_lines
    if warnings:
        report["warnings"] = warnings

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render_text(report, tasks_path=os.path.basename(tasks_path),
                          preds_path=os.path.basename(preds_path),
                          warnings=warnings, verbose=args.verbose))
    return report["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
