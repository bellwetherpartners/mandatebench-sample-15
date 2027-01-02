# Licence scope, data attribution and sample-only notice

`LICENSE` holds the MIT licence for the code. This file records the rest of the
repository's licence terms (moved here verbatim so that GitHub and tooling can
recognise the MIT licence in `LICENSE`). Both files apply together.

## Scope

- Code: `grade.py`, `mcp_server.py`, `test_mcp.py`, `Dockerfile` — MIT (see `LICENSE`). The agent skill text
  (`skills/mandatebench-13f-eval/SKILL.md`) is documentation and may be reused under the same MIT terms.
- Sample task data: `sample_tasks_15.jsonl`, `answers_sample_15.jsonl`,
  `predictions_perfect.jsonl`, `predictions_buggy_llm.jsonl` — CC BY 4.0
  (https://creativecommons.org/licenses/by/4.0/), attribution: "MandateBench".
- Underlying SEC EDGAR data — public domain.

## Sample-only notice

This repository ships the free 15-task sample only (tasks MB-Q3-2026-001 to
MB-Q3-2026-015). It does not include the remaining 105 tasks of the MandateBench
Q3 2026 Full Pack (tasks 016-120) or the full provenance document, which are a
separate one-company commercial licence:
https://bellwetherpartners.gumroad.com/l/mandatebench

MandateBench is an engineering evaluation artifact. It is not investment,
legal, accounting, or tax advice, and it is not affiliated with, endorsed by,
or sponsored by the U.S. Securities and Exchange Commission.
