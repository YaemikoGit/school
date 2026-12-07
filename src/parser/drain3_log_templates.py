#!/usr/bin/env python3
"""Write aggregated Drain3 template counts for TCC log files."""

from __future__ import annotations

import argparse
from pathlib import Path

from .log_parser.main import main as run_pipeline


SCRIPT_DIR = Path(__file__).resolve().parent


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "log_dir",
        nargs="?",
        type=Path,
        default=SCRIPT_DIR / "Logs" / "muat2kcw_20250428",
        help="directory containing .log files",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=SCRIPT_DIR / "events_dictionary_masked.csv",
        help="CSV output path",
    )
    args = parser.parse_args(argv)
    return run_pipeline([str(args.log_dir), "--output", str(args.output)])


if __name__ == "__main__":
    raise SystemExit(main())
