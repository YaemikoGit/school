from __future__ import annotations
from pathlib import Path
import compileall
import subprocess
import sys

from src.parser.log_parser.main import get_project_root



PROJECT_ROOT = get_project_root()


def main() -> int:
    print("Checking Python syntax...")
    if not compileall.compile_dir(PROJECT_ROOT / "src", quiet=1):
        print("Python syntax check failed.", file=sys.stderr)
        return 1

    print("Checking catalogue CLI help...")
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "src.parser.drain3_log_templates",
                "--help",
            ],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as error:
        print(f"Could not run catalogue CLI help check: {error}", file=sys.stderr)
        return 1

    if result.returncode != 0:
        print(
            f"Catalogue CLI help check failed with exit code {result.returncode}.",
            file=sys.stderr,
        )
        if result.stderr:
            print(result.stderr, file=sys.stderr, end="")
        return 1

    if "usage:" not in result.stdout.lower():
        print("Catalogue CLI help output did not contain usage information.", file=sys.stderr)
        return 1

    print("Baseline checks passed: Python syntax and catalogue CLI help.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
