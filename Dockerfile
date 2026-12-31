# MandateBench — Sample 15 · MCP server (stdio, Python standard library only)
#
#   docker build -t mandatebench-sample-15 .
#   docker run --rm -i mandatebench-sample-15        # MCP JSON-RPC 2.0 over stdin/stdout
#
# No secrets, no third-party packages, no network access needed at runtime.
FROM python:3.12-slim

LABEL org.opencontainers.image.title="MandateBench — Sample 15 MCP server" \
      org.opencontainers.image.description="SEC Form 13F filing-agent grader: 15 tasks + deterministic scorer over MCP stdio (3 tools)" \
      org.opencontainers.image.source="https://github.com/bellwetherpartners/mandatebench-sample-15" \
      org.opencontainers.image.licenses="MIT"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Unprivileged runtime user: no shell, cannot write to /app.
RUN useradd --no-create-home --uid 10001 --shell /usr/sbin/nologin app

# Only what the server reads: the MCP server, the grader it loads, the Sample 15
# task file, and the two prediction baselines used by `--selftest`.
# All owned by root and read-only for the runtime user.
COPY grade.py mcp_server.py sample_tasks_15.jsonl predictions_perfect.jsonl predictions_buggy_llm.jsonl ./

USER app

# stdio transport — nothing to EXPOSE. The server exits cleanly (code 0) on EOF.
CMD ["python3", "-u", "mcp_server.py"]
