from __future__ import annotations

import argparse
import sys
from pathlib import Path

from src.parser.log_parser.trace import (
    load_catalogue_entry,
    write_template_traces,
)
from .main import get_project_root



PROJECT_ROOT = get_project_root()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Write a five-minute context trace for every occurrence matching "
            "one catalogue data row."
        )
    )
    parser.add_argument(
        "--catalogue",
        type=Path,
        default=PROJECT_ROOT / "template-summary" / "template-summary.csv",
        help="catalogue CSV (default: <project>/template-summary/template-summary.csv)",
    )
    parser.add_argument(
        "--catalogue-row",
        required=True,
        type=int,
        help="1-based data-row number in the catalogue CSV (header excluded)",
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=PROJECT_ROOT / "Logs",
        help="directory containing the ordered .log files to search",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="trace output directory (default: <project>/trace-log)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        entry = load_catalogue_entry(
            args.catalogue,
            row_number=args.catalogue_row,
        )
        result = write_template_traces(
            args.log_dir,
            entry,
            output_dir=args.output_dir,
        )
    except (OSError, LookupError, ValueError) as error:
        parser.error(str(error))
        return 2

    if result.count_mismatch:
        print(
            f"Warning: catalogue count is {result.catalogue_count}, but "
            f"{result.match_count} matching occurrences were found.",
            file=sys.stderr,
        )

    print(
        f"Catalogue row: {entry.row_number} | "
        f"catalogue count: {result.catalogue_count} | "
        f"matches found: {result.match_count} | "
        f"traces written: {len(result.traces)} | "
        f"output directory: {result.output_dir}"
    )
    for trace in result.traces:
        print(
            f"Trace saved: {trace.output_path} | "
            f"{trace.source_path.name}:{trace.start_line}-{trace.end_line} | "
            f"context records: {trace.context_record_count}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
