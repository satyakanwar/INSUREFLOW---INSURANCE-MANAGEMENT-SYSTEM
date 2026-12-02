"""PostToolUse hook: format and lint-fix any Python file Claude just edited (deterministic style, no debates)."""

import json
import shutil
import subprocess
import sys


def main() -> int:
    try:
        data = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0
    path = str(data.get("tool_input", {}).get("file_path", ""))
    if not path.endswith(".py") or "/migrations/versions/" in path.replace("\\", "/"):
        return 0
    ruff = shutil.which("ruff")
    if ruff is None:
        return 0
    subprocess.run([ruff, "format", path], capture_output=True, check=False)  # noqa: S603
    res = subprocess.run([ruff, "check", "--fix", path], capture_output=True, text=True, check=False)  # noqa: S603
    if res.returncode != 0:
        print(f"ruff found issues in {path}:\n{res.stdout[-2000:]}", file=sys.stderr)
        return 2  # surfaces the lint errors to Claude so it fixes them now
    return 0


if __name__ == "__main__":
    sys.exit(main())
