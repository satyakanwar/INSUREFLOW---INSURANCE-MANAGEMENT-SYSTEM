"""PreToolUse hook: block destructive or high-impact shell commands unless a human runs them.

Exit code 2 blocks the command and shows the reason to Claude, which must then ask the user.
"""

import json
import re
import sys

BLOCK = [
    (r"\bdrop\s+(database|table|schema)\b", "dropping databases/tables needs explicit human approval"),
    (r"\btruncate\s+", "truncating tables needs explicit human approval"),
    (r"alembic\s+(-x\s+\S+\s+)?downgrade", "migration downgrades need explicit human approval"),
    (r"docker\s+compose\b.*\bdown\b.*(-v|--volumes)", "removing Docker volumes deletes data"),
    (r"rm\s+-[a-z]*r[a-z]*f?\s+.*\b(var|backend|frontend|libs)\b", "recursive delete of project folders"),
    (r"Remove-Item\b.*-Recurse.*\b(var|backend|frontend|libs)\b", "recursive delete of project folders"),
    (r"git\s+push\b.*(--force|-f)\b", "force push"),
    (r"--no-verify\b", "skipping hooks/checks is not allowed"),
    (r"pytest\b.*(--deselect|-k\s+['\"]?not\b)", "deselecting tests hides failures; fix the test instead"),
    (r"\b(cat|type|Get-Content)\b.*(\.env\b|jwt_private\.pem|local-secrets\.json|demo-credentials)", "reading secrets"),
    (r"deploy|ssh\s+\S+@", "production access/deployment requires a human"),
]


def main() -> int:
    try:
        data = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0
    cmd = str(data.get("tool_input", {}).get("command", ""))
    for pattern, reason in BLOCK:
        if re.search(pattern, cmd, re.IGNORECASE):
            print(f"Blocked by InsureFlow guard: {reason}. Explain the command to the user and let them run it.", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
