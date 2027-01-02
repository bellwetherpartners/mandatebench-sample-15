---
name: mandatebench-13f-eval
description: Self-check an agent's answers about SEC Form 13F filings with MandateBench — 15 verified tasks across 9 trap families and a deterministic, stdlib-only grader that runs locally over MCP (tools list_tasks, get_task, grade_submission) or the command line. Use when an agent must answer or verify 13F holdings questions (issuer-level aggregation, CUSIP parsing, thousands-vs-dollars units, option lines, weight vs share count, filing date vs period, value vs AUM) or when scoring a filing agent against a fixed benchmark.
---

# MandateBench — SEC Form 13F filing-agent evaluation skill

MandateBench is a deterministic test suite for AI agents that read SEC Form 13F-HR filings.
Every task comes from a real public SEC EDGAR filing (Q3 2026, period of report 2026-09-30),
has one exact answer, a tolerance, and a set of **labelled distractors** — the known wrong
answers real agents produce — so a miss tells you *which mistake* the agent made.

- **Code:** MIT (`grade.py`, `mcp_server.py`, `test_mcp.py`) · **Sample data:** CC BY 4.0 (attribution `MandateBench`)
- **Runs locally:** Python 3.8+ standard library only — no packages, no API key, no network, no LLM-as-judge
- **Deterministic:** same answers in → same report, same exit code, every time
- **Free sample:** tasks `MB-Q3-2026-001` … `MB-Q3-2026-015` (the first 15 of the 120-task Full Pack)

## Setup (one minute)

```bash
git clone https://github.com/bellwetherpartners/mandatebench-sample-15.git
cd mandatebench-sample-15
python3 grade.py --selftest          # SELFTEST OK - 31 assertions (15/15 PASS, 5/15 FAIL)
python3 mcp_server.py --selftest     # MCP SELFTEST OK - 26 assertions
python3 test_mcp.py                  # MCP STDIO TEST OK - 36 assertions (real stdio subprocess)
```

Keep these files together in one folder: `mcp_server.py`, `grade.py`, `sample_tasks_15.jsonl`,
`predictions_perfect.jsonl`, `predictions_buggy_llm.jsonl`.

## Option A — MCP server (stdio JSON-RPC 2.0, MCP 2024-11-05)

`mcp_server.py` is a local MCP server. Register it in any MCP client (Claude Desktop, Cursor, …):

```json
{
  "mcpServers": {
    "mandatebench": {
      "command": "python3",
      "args": ["/absolute/path/to/mandatebench-sample-15/mcp_server.py"]
    }
  }
}
```

The client starts the server and speaks newline-delimited JSON-RPC 2.0 over stdin/stdout
(`initialize` → `notifications/initialized` → `tools/list` → `tools/call`).

### Tools

| Tool | Arguments | Returns |
|---|---|---|
| `list_tasks` | optional `trap`, `difficulty` (`easy`/`medium`/`hard`), `answer_type`, `include_questions` (default true) | the 15 tasks (id, trap, difficulty, answer_type, unit, question) and the 9 trap categories with counts |
| `get_task` | `task_id` (e.g. `MB-Q3-2026-001`), optional `reveal_answer` (default `false`) | full question, SEC EDGAR source (`filer`, `cik`, `accession`, `period_of_report`, `filed`, `index_url`, `information_table_url`), grading criteria (`answer_type`, `unit`, `tolerance`, `case_sensitive`, `rule`, `answer_hint`) and `answer_visibility` stating whether the answer is included |
| `grade_submission` | `submission` — a JSON object `{"MB-Q3-2026-001": 71.54}`, an array of `{"id","answer"}`, a JSONL string, or plain `MB-Q3-2026-001: 71.54` lines — **or** `task_id` + `answer` for one answer; optional `fail_under` (default 100.0), `include_expected` (default true) | score (`passed`/`total`, `score_pct`), `result` PASS/FAIL, `exit_code`, `by_trap` breakdown (worst first), per-task rows with `status` PASS/FAIL/MISSING and `matched_distractor` (the named mistake) on a miss |

**Answer handling.** `get_task` withholds the ground-truth answer, evidence and distractors by
default, so an agent under test answers from the filing rather than from the task file; the response
says explicitly `answer_visibility.answer_included: false`. Pass `reveal_answer: true` only for
grader/reviewer use. Note that the free Sample 15 is public (CC BY 4.0) — its answers are published
in `sample_tasks_15.jsonl`, so treat a sample score as a sanity check, not a blind holdout.

**Other task files.** Point the server at a task file with the same JSONL schema (for example a
Full Pack you bought) with `--tasks path/to/tasks.jsonl` or the environment variable
`MANDATEBENCH_TASKS`; the tools and grader are unchanged.

## Option B — command line (no MCP client)

```bash
python3 grade.py --list                                                  # list the 15 questions
python3 grade.py sample_tasks_15.jsonl my_agent.jsonl                    # text report, exit 0/1
python3 grade.py sample_tasks_15.jsonl my_agent.jsonl --json             # machine-readable report
python3 grade.py sample_tasks_15.jsonl my_agent.jsonl --fail-under 80    # CI gate
```

Exit codes: `0` score ≥ `fail_under` · `1` below · `2` usage / I/O error.

## Workflow — grading an agent on the Sample 15

1. **`list_tasks`** — see the 15 tasks and the 9 trap families. Filter with `trap` to drill one failure mode.
2. **`get_task(task_id)`** — read the question, the grading rule and the EDGAR source. The agent under
   test answers from the filing at `source.index_url` / `source.information_table_url`, not from memory.
   Do not pass `reveal_answer: true` to the agent under test.
3. **Collect answers** as `{"MB-Q3-2026-001": 71.54, "MB-Q3-2026-004": "92343E102", ...}` — the raw
   answer as the agent wrote it; the grader normalises formats.
4. **`grade_submission`** — read `score_pct`, `result` and `exit_code`; read `by_trap` worst first;
   for every `FAIL` read `matched_distractor` (value + why) — that is the named mistake.
5. **Partial submissions:** any task id you did not submit counts as `MISSING` (not passed); the score
   is always out of the full 15-task set. Submit the whole set for a real score.

## Answer formats the grader accepts

| answer_type | Accepted input | Rule |
|---|---|---|
| `number` | JSON number or string: `71.54%`, `$36,374,651,401`, `USD 4,470,866,000`, `304.2 billion`, `4.47B`, `(25,640)` = −25640, unicode minus | absolute `tolerance`; percent answers are in **percentage points** (71.54 = 71.54%) |
| `boolean` | `true`/`false`, `yes`/`no`, `t`/`f`, `1`/`0` | exact |
| `string` | trimmed, surrounding quotes stripped | case-insensitive unless the task sets `case_sensitive: true` (task 004: the CUSIP `92343E102` is case-sensitive) |

Task 001 example: answer `71.54` with `tolerance: 0.02` accepts 71.52 – 71.56.

## Worked example (task MB-Q3-2026-001)

```
get_task {"task_id": "MB-Q3-2026-001"}
→ question: Berkshire Hathaway Q3 2026 13F-HR — % of total reported value in the five largest
  issuers once all lines of the same issuer are combined (2 dp)
  grading: number · unit percent · tolerance 0.02 · answer_included: false
  source: accession 0001193125-26-463399 · index_url / information_table_url on sec.gov
```

If the agent answers `68.5` (top-5 ranked by CUSIP class — Alphabet Class A and C counted separately):

```
grade_submission {"submission": {"MB-Q3-2026-001": 68.5}}
→ MB-Q3-2026-001 FAIL · matched_distractor 68.5 — "top-5 ranked by CUSIP class instead of issuer …"
```

Answer `71.54` (or `"71.54%"`) → PASS.

## The 9 trap families in the Sample 15 (17 in the Full Pack)

| Trap | What goes wrong for agents |
|---|---|
| `issuer_aggregation` | A filing is a list of lines, not issuers: combine every line of the same issuer (Alphabet has 5 lines over two share classes, Apple 12). |
| `cusip_parsing` | CUSIPs are 9-character strings: leading zeros (`037833100`) and letters (`92343E102`) matter; numeric casts corrupt them. |
| `weight_vs_shares` | Weight can rise while shares fall: "weight up" ≠ "bought". |
| `units_scale` | 13F value columns can be thousands or dollars: check each filing's unit. |
| `option_lines` | Calls and puts are separate lines at the same CUSIP (valued at underlying market value). |
| `multi_line_issuer` | Same issuer + same CUSIP can appear on several lines and must be summed. |
| `filing_date_vs_period` | Period of report is not the filing date; the 45-day deadline can land on a weekend. |
| `value_not_aum` | A 13F value total is Section 13(f) securities only — not AUM. |
| `exact_dollar_vs_rounded` | A rounded display figure ($304.2B) is not the exact reported value. |

## Troubleshooting

- **`answer_included: false` / no `answer` field** — by design. Use `reveal_answer: true` only as the grader/reviewer.
- **`MISSING` rows** — you did not submit those task ids; they count as not passed.
- **Unknown `task_id`** — the tool result has `isError: true` and lists the ids available on this server.
- **Unknown tool** — JSON-RPC error `-32602`; check `tools/list`.
- **Server does not start** — run `python3 mcp_server.py --selftest` and `python3 test_mcp.py` from the repo folder;
  `grade.py` and `sample_tasks_15.jsonl` must sit next to `mcp_server.py`.

## Scope, licence and disclaimer

- **Code** (`grade.py`, `mcp_server.py`, `test_mcp.py`): MIT License.
- **Sample task data** (`sample_tasks_15.jsonl`, `answers_sample_15.jsonl`, `predictions_*.jsonl`): CC BY 4.0 —
  attribution: `MandateBench`.
- **Underlying SEC EDGAR data:** public domain (U.S. Securities and Exchange Commission).
- **Full Pack** (120 tasks, tasks 016–120, 17 trap families) is a separate paid product — one-company commercial
  licence, not included in this repository: https://mandatebench.com/ · terms: https://mandatebench.com/terms/
- **Not investment, legal, accounting or tax advice.** MandateBench is an engineering evaluation artifact;
  nothing here is a recommendation to buy or sell any security. MandateBench is not affiliated with,
  endorsed by, or sponsored by the U.S. Securities and Exchange Commission.
- Source: https://github.com/bellwetherpartners/mandatebench-sample-15 · Terms: https://mandatebench.com/terms/
