#!/usr/bin/env python3
"""PreToolUse guardrail for Claude Code in this repo.

- DENY: any read/write/search of secret files (.env*, keys, certs, credentials),
        and shell commands that would print secrets or environment variables.
- ASK:  every database / migration / container / destructive / publishing command,
        with an explicit reason so the user knows what they are approving.

Fails closed: settings.json runs this with onFailure=block.
"""

import json
import re
import sys

# .env, .env.local, .env.production ... but NOT .env.example / .env.sample / .env.template
SECRET_FILE = re.compile(
    r"""(
        (^|[/\s'"=])\.env(?!\.(example|sample|template)\b)(\.[\w.-]+)?($|[\s'"/;|&)])
      | \.(pem|key|p12|pfx|jks|keystore)\b
      | (^|[/\s'"])id_(rsa|dsa|ecdsa|ed25519)\b
      | (^|[/\s'"])(credentials|secrets?)(\.(json|ya?ml|toml|ini|txt))?($|[\s'"/;|&)])
      | (^|[/\s'"])\.(netrc|pgpass|npmrc|pypirc)\b
      | (^|[/\s'"])\.(aws|ssh|gnupg|docker)/
    )""",
    re.IGNORECASE | re.VERBOSE,
)

# The guardrails themselves: only the human edits these
GUARDRAIL_PATH = re.compile(
    r"\.claude/(settings(\.local)?\.json|hooks(/|\b))|\.secrets\.baseline|\.pre-commit-config\.yaml"
)
WRITE_OP = re.compile(
    r"""(?<![0-9&])>(?!&)          # redirect into a file (not 2>&1)
      | \b(sed|perl)\s+(-\w*\s+)*-\w*i | \btee\b | \b(mv|cp|rm|ln|dd|truncate|chmod|chown|install)\b
      | \bgit\s+(checkout|restore|reset|stash|apply|am)\b | \bpatch\b
      | \bopen\(|\.write|write_text|unlink|os\.remove|shutil
    """,
    re.VERBOSE,
)

# Shell commands that dump environment variables / secret values
ENV_DUMP = re.compile(
    r"""(^|[;&|`(]\s*)(printenv|env|export\s+-p|set|declare\s+-x)\s*($|[;&|)])
      | \$\{?\w*(KEY|TOKEN|SECRET|PASSWORD|PASSWD|DATABASE_URL|CREDENTIAL)\w*\}?
      | \bsource\s+\S*\.env\b
      | \bdotenv\b
      | \bos\.environ\b|\bprocess\.env\b|\bget_settings\(\)\.(openai_api_key|database_url)
    """,
    re.IGNORECASE | re.VERBOSE,
)

# Database / migrations / containers: always require explicit approval
DB_OPS = re.compile(
    r"""\b(psql|pg_dump|pg_restore|pg_dumpall|createdb|dropdb|pgcli|sqlite3|mysql|redis-cli)\b
      | \balembic\b
      | \bdocker(-compose)?\b
      | \bmake\s+(migrate|db-up|db-down|install|dev|backend)\b
      | \b(DROP|TRUNCATE|ALTER|CREATE|GRANT|REVOKE)\s+(TABLE|DATABASE|SCHEMA|INDEX|ROLE|USER|EXTENSION)\b
      | \bDELETE\s+FROM\b|\bINSERT\s+INTO\b|\bUPDATE\s+\w+\s+SET\b
      | \bcreate_all\b|\bdrop_all\b|\bAsyncPostgresSaver\b|\.setup\(\)
    """,
    re.IGNORECASE | re.VERBOSE,
)

# Destructive / outward-facing / install commands: always require explicit approval
RISKY_OPS = re.compile(
    r"""\brm\s|\brmdir\b|\bmv\s|\bshred\b|\btruncate\b|\bchmod\b|\bchown\b
      | \bgit\s+(push|commit|reset|rebase|clean|checkout\s+--|restore|branch\s+-D|tag|merge)\b
      | \bgh\s+(pr|repo|release)\b
      | \b(uv|pip|pnpm|npm|yarn|brew)\s+(add|remove|install|uninstall|i|up|update|upgrade)\b
      | \bcurl\b.*\s-(X|d|F|-data)|\bwget\b
      | \bkill(all)?\b|\bsudo\b
    """,
    re.IGNORECASE | re.VERBOSE,
)


def decide(decision: str, reason: str) -> None:
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": decision,
                    "permissionDecisionReason": reason,
                }
            }
        )
    )
    sys.exit(0)


def main() -> None:
    data = json.load(sys.stdin)
    tool = data.get("tool_name", "")
    tin = data.get("tool_input", {}) or {}

    if tool in ("Read", "Edit", "Write", "MultiEdit", "NotebookEdit"):
        path = tin.get("file_path") or tin.get("notebook_path") or ""
        if SECRET_FILE.search(path):
            decide("deny", f"GUARDRAIL: access to secret file '{path}' is blocked.")
        if tool != "Read" and GUARDRAIL_PATH.search(path):
            decide("deny", "GUARDRAIL: guardrail config is human-edit only. Ask the user to change it.")

    elif tool in ("Grep", "Glob"):
        target = " ".join(str(tin.get(k, "")) for k in ("path", "pattern", "glob"))
        if SECRET_FILE.search(target):
            decide("deny", "GUARDRAIL: searching secret files is blocked.")

    elif tool == "Bash":
        cmd = tin.get("command", "")
        if SECRET_FILE.search(cmd):
            decide("deny", "GUARDRAIL: shell access to secret files (.env, keys, creds) is blocked.")
        if GUARDRAIL_PATH.search(cmd) and WRITE_OP.search(cmd):
            decide("deny", "GUARDRAIL: modifying guardrail config via shell is blocked (human-edit only).")
        if ENV_DUMP.search(cmd):
            decide("deny", "GUARDRAIL: commands that print env vars or secret values are blocked.")
        if DB_OPS.search(cmd):
            decide("ask", "GUARDRAIL: DATABASE / container operation. Needs your explicit approval.")
        if RISKY_OPS.search(cmd):
            decide("ask", "GUARDRAIL: destructive, install, or publishing command. Needs your approval.")

    sys.exit(0)  # no opinion: normal permission rules apply


if __name__ == "__main__":
    main()
