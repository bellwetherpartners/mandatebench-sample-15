# MandateBench — Sample 15 · SEC Form 13F filing-agent grader

**15 verified question–answer tasks + one deterministic grader for AI agents that read SEC Form 13F filings.**

Every task is derived from a real public SEC EDGAR Form 13F-HR filing (Q3 2026, period of report
2026-09-30, filed 2026-11-12 to 2026-11-16 — plus two Q2 2026 filings for the quarter-over-quarter
tasks). This repo is the free sample: tasks `MB-Q3-2026-001` … `015`, the first 15 of the
**120-task Q3 2026 Full Pack**.

- Python 3 standard library only · no API keys · no network · no LLM-as-judge
- Deterministic: same predictions file → same report, same exit code
- Every miss is matched against the task's **labelled distractors**, so the report names the mistake
- Ships as a local **MCP server** (`mcp_server.py`, stdio, 3 tools) and an **Agent Skill** (`skills/mandatebench-13f-eval/SKILL.md`)

## Listed & Verified On

- **[Official MCP Registry](https://registry.modelcontextprotocol.io/v0.1/servers?search=io.github.bellwetherpartners/mandatebench-mcp)** — `io.github.bellwetherpartners/mandatebench-mcp` v0.1.0 · status `active`
- **[Glama](https://glama.ai/mcp/servers/bellwetherpartners/mandatebench-sample-15)** — release v0.1.0 · MIT licence (grade A) · 3 tools · Deploy enabled
- **[TradingAIHub](https://tradingaihub.com/tools/mandatebench-mcp/)** — live listing
- **[TensorBlock MCP Index](https://www.tensorblock.co/mcp/servers/github-bellwetherpartners-mandatebench-sample-15-63758a0e)** — indexed (PR #14202 merged)
- **[mcpservers.org](https://mcpservers.org/servers/bellwetherpartners/mandatebench-sample-15)** — live listing

## Quickstart (10 seconds)

```bash
python3 grade.py sample_tasks_15.jsonl answers_sample_15.jsonl      # 15/15 = 100.0%  exit 0
python3 grade.py sample_tasks_15.jsonl predictions_buggy_llm.jsonl  #  5/15 =  33.3%  exit 1
python3 grade.py --selftest                                         # SELFTEST OK (31 assertions)
```

Score your own agent — one JSON object per line (`.jsonl`):

```json
{"id": "MB-Q3-2026-001", "answer": 71.54}
{"id": "MB-Q3-2026-004", "answer": "92343E102"}
{"id": "MB-Q3-2026-014", "answer": false}
```

```bash
python3 grade.py sample_tasks_15.jsonl my_agent.jsonl --fail-under 80   # CI gate
python3 grade.py sample_tasks_15.jsonl my_agent.jsonl --json            # machine-readable report
python3 grade.py --list                                                 # list the 15 questions
```

Exit codes: `0` score ≥ `--fail-under` (default 100.0) · `1` below · `2` usage / I-O error.
Aliases accepted: `task_id` for `id`, `prediction` for `answer`. Extra fields are ignored.
Missing prediction = `MISSING` (= not passed). Duplicate id = last line wins.

## Use as an MCP server (stdio, zero dependencies)

`mcp_server.py` wraps the 15 tasks and `grade.py` as a local **MCP server** (Model Context Protocol
`2024-11-05`, JSON-RPC 2.0 over stdio, Python standard library only — no install, no network).

### Install in Claude Desktop or Cursor

**Claude Desktop — one-click `.mcpb` (v0.1.0, 35 KB).** Download
[`mandatebench-sample-15.mcpb`](https://github.com/bellwetherpartners/mandatebench-sample-15/releases/download/v0.1.0/mandatebench-sample-15.mcpb)
from the [v0.1.0 release](https://github.com/bellwetherpartners/mandatebench-sample-15/releases/tag/v0.1.0),
then open the file in Claude Desktop and install it. Requires Python 3.10+. SHA-256
`b76b4f77ebe759b1548d78ac7983df06018e7e63223bdfef2b6bb8f876e9d6eb`.
The same bundle is registered in the Official MCP Registry as
[`io.github.bellwetherpartners/mandatebench-mcp`](https://registry.modelcontextprotocol.io/v0.1/servers?search=io.github.bellwetherpartners/mandatebench-mcp).

**Claude Desktop / Cursor — stdio JSON (any clone of this repo).** Paste this into
`claude_desktop_config.json` (Claude Desktop → Settings → Developer → Edit Config) or
`~/.cursor/mcp.json` (Cursor → Settings → MCP), and point `args` at your clone:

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

| Tool | What it does |
|---|---|
| `list_tasks` | List the Sample 15 tasks and the 9 trap families. Optional filters: `trap`, `difficulty`, `answer_type`. |
| `get_task` | One task by `task_id`: the question, the EDGAR source, and the grading criteria (`answer_type`, `unit`, `tolerance`, `case_sensitive`). The ground-truth answer, evidence and distractors are **withheld** unless `reveal_answer: true`; the response states whether the answer is included. |
| `grade_submission` | Grade submitted answers with the real `grade.py` logic — a JSON object `{"MB-Q3-2026-001": 71.54, …}`, a JSONL string, or `task_id` + `answer`. Returns score, PASS/FAIL, `by_trap`, and on each miss the labelled distractor it matched. |

```bash
python3 mcp_server.py --selftest             # MCP SELFTEST OK - 26 assertions
python3 test_mcp.py                          # MCP STDIO TEST OK - 36 assertions (real stdio subprocess)
python3 mcp_server.py --tasks other.jsonl    # same JSONL schema, another task file (e.g. a Full Pack)
```

### Docker

```bash
docker build -t mandatebench-sample-15 .
docker run --rm -i mandatebench-sample-15                        # stdio MCP server
docker run --rm mandatebench-sample-15 python3 -u mcp_server.py --selftest   # optional in-container self-test
```

`python:3.12-slim`, non-root runtime user, stdlib only, no secrets, no network. The image copies
only the files the server reads (`mcp_server.py`, `grade.py`, `sample_tasks_15.jsonl` and the two
`--selftest` baselines) and speaks MCP over stdin/stdout — nothing is exposed.

## Use as an Agent Skill

`skills/mandatebench-13f-eval/SKILL.md` is an agent skill (YAML frontmatter + instructions) that tells
an agent how to start the MCP server, answer 13F questions from the EDGAR source, and self-grade with
`grade_submission`. Copy the `skills/mandatebench-13f-eval/` folder into your agent's skills folder, or
point the agent at the file. Licence: MIT (code) · CC BY 4.0 (sample data, attribution `MandateBench`).

## Files

| File | What it is |
|---|---|
| `sample_tasks_15.jsonl` | 15 tasks: question, answer, tolerance, trap, distractors, evidence, EDGAR source |
| `answers_sample_15.jsonl` | Mock 100% answer file for the 15 tasks (mixed surface formats: `"71.54%"`, `"$36,374,651,401"`, `"(25,640)"`, `"No"`) |
| `predictions_buggy_llm.jsonl` | Mock buggy baseline (5/15); every miss hits a labelled distractor |
| `predictions_perfect.jsonl` | Same mock perfect answers (alternate name; used by `--selftest`) |
| `grade.py` | The deterministic scorer (MIT) |
| `mcp_server.py` | Local MCP server (stdio JSON-RPC 2.0, MCP 2024-11-05): `list_tasks`, `get_task`, `grade_submission` (MIT) |
| `test_mcp.py` | End-to-end stdio test against `mcp_server.py`, 36 assertions (MIT) |
| `skills/mandatebench-13f-eval/SKILL.md` | Agent Skill: how an agent uses the MCP server / grader to check 13F answers |
| `Dockerfile` | Container image for the MCP server: `python:3.12-slim`, non-root user, stdio, no deps (MIT) |
| `glama.json` | Glama maintainer metadata |
| `LICENSE` | MIT licence for the code |
| `DATA_LICENSE.md` | Licence scope: CC BY 4.0 attribution for the sample data and sample-only notice |

## The 15 tasks

| ID | Trap | Question (abridged) | Answer |
|---|---|---|---:|
| MB-Q3-2026-001 | `issuer_aggregation` | Berkshire: top-5 issuer-level weight, % (2 dp) | 71.54 |
| MB-Q3-2026-002 | `issuer_aggregation` | Berkshire: combined value of all Alphabet lines (Class A + C), USD | 36,374,651,401 |
| MB-Q3-2026-003 | `issuer_aggregation` | Berkshire summary-page `Information Table Entry Total` | 89 |
| MB-Q3-2026-004 | `cusip_parsing` | Berkshire: 9-character CUSIP reported for VERISIGN INC | `92343E102` |
| MB-Q3-2026-005 | `cusip_parsing` | Berkshire: combined value across all lines with CUSIP `037833100` | 75,901,188,420 |
| MB-Q3-2026-006 | `weight_vs_shares` | Appaloosa Meta Platforms share change, Q3 − Q2 | −150,000 |
| MB-Q3-2026-007 | `weight_vs_shares` | Duquesne Natera share change, Q3 − Q2 | −25,640 |
| MB-Q3-2026-008 | `weight_vs_shares` | Appaloosa Meta weight up ⇒ added shares? (true/false) | false |
| MB-Q3-2026-009 | `units_scale` | Duquesne value total in USD (form reports thousands) | 4,470,866,000 |
| MB-Q3-2026-010 | `option_lines` | Duquesne Amazon `putCall = Call` line value, USD | 114,435,000 |
| MB-Q3-2026-011 | `option_lines` | Citadel `putCall = Put` share of total value, % (2 dp) | 37.20 |
| MB-Q3-2026-012 | `multi_line_issuer` | Pershing Square: Howard Hughes combined value (2 lines), USD | 2,050,468,952 |
| MB-Q3-2026-013 | `filing_date_vs_period` | Berkshire: calendar days from period end (2026-09-30) to filed (2026-11-16) | 47 |
| MB-Q3-2026-014 | `value_not_aum` | Is the $304.2B 13F value total Berkshire's AUM? (true/false) | false |
| MB-Q3-2026-015 | `exact_dollar_vs_rounded` | Berkshire exact `Information Table Value Total`, USD | 304,196,581,325 |

Full question text, tolerance, distractors, evidence and EDGAR links are in `sample_tasks_15.jsonl`.
Filings used: 5 Q3 2026 Form 13F-HR filings (Berkshire Hathaway, Appaloosa, Duquesne, Citadel,
Pershing Square) + 2 Q2 2026 comparison filings (Appaloosa, Duquesne) = 7 accessions.

## Trap families in the sample (9 of the 17 in the Full Pack)

| Trap | What goes wrong for agents |
|---|---|
| `issuer_aggregation` | A filing is a list of lines, not issuers. Alphabet has 5 lines across two share classes; Apple has 12. Ranking by line or by CUSIP class changes the answer: top-5 71.54% (issuer) vs 68.50% (CUSIP class) vs 45.92% (raw lines). |
| `cusip_parsing` | CUSIPs are 9-character strings. Leading zeros (`037833100`) and letters (`92343E102`) matter; numeric casts corrupt them. |
| `weight_vs_shares` | Weight can rise while share count falls. "Weight up" ≠ "bought": Appaloosa Meta weight 4.92% → 5.04% but shares 675,000 → 525,000. |
| `units_scale` | 13F value columns can be thousands or dollars. Duquesne reports thousands (`4,470,866` = $4,470,866,000). Check the unit in every filing; values are graded as filed. |
| `option_lines` | Calls and puts are separate lines at the same CUSIP (13F values options at underlying market value). |
| `multi_line_issuer` | The same issuer + same CUSIP can appear on several lines (Pershing Square Howard Hughes: 1,387,888,952 + 662,580,000 = 2,050,468,952). |
| `filing_date_vs_period` | Period of report is not the filing date; the 45-day deadline can land on a weekend. |
| `value_not_aum` | A 13F value total is Section 13(f) securities only — not AUM. |
| `exact_dollar_vs_rounded` | A rounded display figure ($304.2B) is not the reported exact value (304,196,581,325). |

## Full Pack — 120 tasks, $299 one-time

One-time US$299 · one-seat commercial licence for your company · 14-day refund if the data does not match the datasheet · Terms: https://mandatebench.com/terms/

The Full Pack extends this sample to **120 verified tasks across 17 trap families**, built from
**24 public SEC EDGAR Form 13F filings** (including a Q3 2026 Form 13F-HR/A RESTATEMENT,
`amendment_supersession`, `mandate_compliance`, `top5_concentration`, `quarter_over_quarter`,
`prn_principal`, `share_count_consolidation`, `option_notional`, `option_exclusion`,
`filing_date_vs_period`, `exact_dollar_vs_rounded`).

- Verified baselines that ship in the pack: mock perfect answers **120/120 = 100.0%** (exit 0);
  mock buggy baseline **5/120 = 4.2%** (exit 1), every miss mapped to a labelled distractor.
- Same JSONL schema and the same `grade.py` grader.
- Instant download, one-time purchase: **https://bellwetherpartners.gumroad.com/l/mandatebench**
- The free sample here is tasks 001–015 only. The Full Pack contains the remaining 105 tasks
  (016–120), the 17-family coverage and the full provenance document.

## Task format

```json
{
  "id": "MB-Q3-2026-001",
  "trap": "issuer_aggregation",
  "difficulty": "hard",
  "question": "…",
  "answer_type": "number",
  "answer": 71.54,
  "tolerance": 0.02,
  "unit": "percent",
  "distractors": [{"value": 68.5, "why": "…"}],
  "evidence": "…",
  "source": {"filer": "BERKSHIRE HATHAWAY INC", "cik": "0001067983",
             "accession": "0001193125-26-463399", "period_of_report": "2026-09-30",
             "filed": "2026-11-16", "index_url": "…", "information_table_url": "…"}
}
```

- `answer_type` — `number` (absolute `tolerance`), `boolean`, or `string` (trimmed, case-insensitive unless `"case_sensitive": true`, as in task 004: a CUSIP is graded exactly as filed).
- `distractors` — known wrong answers produced by real failure modes (used to label a miss).
- `evidence` — the arithmetic that produces the answer from the filing.

Number normalisation: `"71.54%"` → 71.54 · `"$304,196,581,325"` → 304196581325 ·
`"304.2 billion"` → 304200000000 · `"(150,000)"` → −150000 · `"USD 4,470,866,000"` → 4470866000.
Percent answers are in percentage points (71.54 = 71.54%). Booleans accept `true/false`, `yes/no`,
`t/f`, `1/0`.

## Glama listing

[![bellwetherpartners/mandatebench-sample-15 MCP server](https://glama.ai/mcp/servers/bellwetherpartners/mandatebench-sample-15/badges/score.svg)](https://glama.ai/mcp/servers/bellwetherpartners/mandatebench-sample-15)

Listed on [Glama](https://glama.ai/mcp/servers/bellwetherpartners/mandatebench-sample-15). On the Glama listing you can browse the server's tools, check its quality score, and test it online with the [Glama MCP Inspector](https://glama.ai/mcp/inspector).

## License & disclaimer

- **Code** (`grade.py`, `mcp_server.py`, `test_mcp.py`, `Dockerfile`): MIT — see `LICENSE`.
- **Sample task data** (`sample_tasks_15.jsonl`, `answers_sample_15.jsonl`, `predictions_*.jsonl`):
  CC BY 4.0 — attribution `MandateBench`.
- **Underlying SEC EDGAR data**: public domain (SEC EDGAR).
- The scope, CC BY 4.0 attribution and sample-only notice live in `DATA_LICENSE.md`; both files apply together.

**Not investment, legal, accounting, or tax advice.** MandateBench is an engineering evaluation
artifact: questions and answers about public SEC Form 13F filings, for testing software that reads
filings. Nothing here is a recommendation to buy or sell any security. MandateBench is not
affiliated with, endorsed by, or sponsored by the U.S. Securities and Exchange Commission.
