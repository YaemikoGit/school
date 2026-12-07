from __future__ import annotations

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from src.adapters.openstack_parser import parse_openstack_header

from .assembler import assemble_messages
from .csv_writer import write_template_summary
from .drain3_pipeline import learn_templates, match_records
from .header_parser import parse_header
from .reader import iter_log_lines

def get_project_root() -> Path:
    working_directory = Path.cwd().resolve()
    if (working_directory / "pyproject.toml").is_file():
        return working_directory

    for parent in Path(__file__).resolve().parents:
        if (parent / "pyproject.toml").is_file():
            return parent

    return working_directory


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Learn Drain3 templates and write an aggregated TCC log summary."
    )
    parser.add_argument(
        "log_dir",
        type=Path,
        help="directory containing .log files",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        help="CSV output path (default: <log_dir>/drain3_template_summary.csv)",
    )
    
    parser.add_argument(
        "--format",
        choices=["original", "openstack"],
        default="original",
        help="Input log format (default: original)",
    )
    
    return parser


def main(argv: list[str] | None = None) -> int:
    
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.log_dir.is_dir():
        parser.error(f"log directory does not exist: {args.log_dir}")

    files = sorted(args.log_dir.glob("*.log"))
    
    if not files:
        parser.error(f"no .log files found in: {args.log_dir}")

    output_path = args.output or args.log_dir / "drain3_template_summary.csv"
    
    if output_path.resolve() in {
        path.resolve() for path in files
    }:
        parser.error("output path must not overwrite an input log file")

    # with TemporaryDirectory(prefix="drain3-") as directory:
    #     state_path = Path(directory) / "drain3.state"
    #     learned_count = learn_templates(
    #         assemble_messages(iter_log_lines(files)),
    #         state_path,
    #     )
    #     summary_count = write_template_summary(
    #         match_records(assemble_messages(iter_log_lines(files)), state_path),
    #         output_path,
    #     )
    
    # Select the appropriate header parser.
    
    if args.format == "openstack":
        selected_header_parser = parse_openstack_header
    else:
        selected_header_parser = parse_header

    with TemporaryDirectory(prefix="drain3-") as directory:

        state_path = Path(directory) / "drain3.state"

        # First pass: learn templates.
        learned_count = learn_templates(
            assemble_messages(
                iter_log_lines(files),
                header_parser=selected_header_parser,
            ),
            state_path,
        )

        # Second pass: match records against learned templates.
        summary_count = write_template_summary(
            match_records(
                assemble_messages(
                    iter_log_lines(files),
                    header_parser=selected_header_parser,
                ),
                state_path,
            ),
            output_path,
        )

    print(
        f"Files analyzed: {len(files)} | messages learned: {learned_count} | "
        f"summary rows: {summary_count} | CSV saved to: {output_path.resolve()}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
