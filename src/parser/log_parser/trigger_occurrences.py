
from __future__ import annotations

import argparse
import csv
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from src.adapters.openstack_parser import parse_openstack_header

from .assembler import LogRecord, assemble_messages
from .drain3_pipeline import learn_templates, match_records
from .header_parser import LogHeader, parse_header
from .reader import iter_log_lines


HeaderParser = Callable[[str], LogHeader | None]


@dataclass(frozen=True)
class TriggerRule:
    catalogue_row: int
    expected_count: int
    level: str
    component: str
    state: str
    catalogue_cluster_id: str
    template: str


def select_header_parser(log_format: str) -> HeaderParser:
    if log_format == "openstack":
        return parse_openstack_header

    return parse_header


def load_trigger_rule(
    catalogue_path: Path,
    row_number: int,
) -> TriggerRule:

    required_fields = {
        "count",
        "level",
        "component",
        "cluster_id",
        "match_status",
        "template",
    }

    with catalogue_path.open(
        encoding="utf-8-sig",
        newline="",
    ) as stream:

        reader = csv.DictReader(stream)

        if reader.fieldnames is None:
            raise ValueError("Catalogue has no header row.")

        missing = required_fields.difference(reader.fieldnames)

        if missing:
            raise ValueError(
                f"Missing catalogue columns: {sorted(missing)}"
            )

        row = next(
            (
                item
                for number, item in enumerate(reader, start=1)
                if number == row_number
            ),
            None,
        )

    if row is None:
        raise ValueError(
            f"Catalogue data row {row_number} does not exist."
        )

    if row["match_status"].strip() != "matched":
        raise ValueError(
            "Selected catalogue row is not a matched template."
        )

    level = (row["level"] or "").strip()
    component = (row["component"] or "").strip()
    state = (row.get("state") or "").strip()
    template = row["template"] or ""

    if not level or not component or not template.strip():
        raise ValueError(
            "Selected row must contain level, component and template."
        )

    return TriggerRule(
        catalogue_row=row_number,
        expected_count=int(row["count"]),
        level=level,
        component=component,
        state=state,
        catalogue_cluster_id=row["cluster_id"],
        template=template,
    )


def iter_file_records(
    files: list[Path],
    header_parser: HeaderParser,
) -> Iterator[LogRecord]:

    for path in files:
        yield from assemble_messages(
            iter_log_lines([path]),
            header_parser=header_parser,
        )


def is_trigger_occurrence(
    record_match,
    rule: TriggerRule,
) -> bool:

    record = record_match.record
    header = record.header

    if record_match.status != "matched" or header is None:
        return False

    if header.level.strip().casefold() != rule.level.casefold():
        return False

    if header.component.strip() != rule.component:
        return False

    if rule.state and header.state.strip() != rule.state:
        return False

    if record_match.template != rule.template:
        return False

    return True


def write_occurrences(
    occurrences,
    rule: TriggerRule,
    output_path: Path,
) -> None:

    output_path.parent.mkdir(parents=True, exist_ok=True)

    fields = [
        "occurrence_id",
        "catalogue_row",
        "timestamp",
        "source_file",
        "source_stream",
        "start_line",
        "end_line",
        "level",
        "component",
        "state",
        "catalogue_cluster_id",
        "matched_cluster_id",
        "template",
        "message",
    ]

    with output_path.open(
        "w",
        encoding="utf-8-sig",
        newline="",
    ) as stream:

        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()

        for number, result in enumerate(occurrences, start=1):

            record = result.record
            header = record.header

            if header is None:
                continue

            writer.writerow({
                "occurrence_id": f"T{number:05d}",
                "catalogue_row": rule.catalogue_row,
                "timestamp": header.timestamp,
                "source_file": str(record.start_path),
                "source_stream": getattr(
                    header, "source_stream", ""
                ),
                "start_line": record.start_line,
                "end_line": record.end_line,
                "level": header.level,
                "component": header.component,
                "state": header.state,
                "catalogue_cluster_id": rule.catalogue_cluster_id,
                "matched_cluster_id": result.cluster_id,
                "template": result.template,
                "message": record.body,
            })


def main() -> int:

    parser = argparse.ArgumentParser(
        description="Find individual occurrences of a selected "
                    "Drain3 catalogue template."
    )

    parser.add_argument(
        "--log-dir",
        type=Path,
        required=True,
        help="Directory containing the input .log files.",
    )

    parser.add_argument(
        "--catalogue",
        type=Path,
        required=True,
        help="Existing Drain3 template catalogue CSV.",
    )

    parser.add_argument(
        "--catalogue-row",
        type=int,
        required=True,
        help="1-based data row number, excluding the CSV header.",
    )

    parser.add_argument(
        "--format",
        choices=["original", "openstack"],
        default="original",
        help="Log format to parse.",
    )

    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Output CSV path.",
    )

    args = parser.parse_args()

    if not args.log_dir.is_dir():
        parser.error(f"Log directory does not exist: {args.log_dir}")

    if not args.catalogue.is_file():
        parser.error(f"Catalogue does not exist: {args.catalogue}")

    files = sorted(args.log_dir.glob("*.log"))

    if not files:
        parser.error(f"No .log files found in: {args.log_dir}")

    try:
        rule = load_trigger_rule(
            args.catalogue,
            args.catalogue_row,
        )
    except (OSError, ValueError) as error:
        parser.error(str(error))

    selected_parser = select_header_parser(args.format)

    # Learn and match using the same input files and parser.
    with TemporaryDirectory(prefix="prism-trigger-") as temp_dir:

        state_path = Path(temp_dir) / "drain3.state"

        learned_count = learn_templates(
            iter_file_records(files, selected_parser),
            state_path,
        )

        occurrences = [
            result
            for result in match_records(
                iter_file_records(files, selected_parser),
                state_path,
            )
            if is_trigger_occurrence(result, rule)
        ]

    write_occurrences(
        occurrences,
        rule,
        args.output,
    )

    print(f"Files analyzed: {len(files)}")
    print(f"Messages learned: {learned_count}")
    print(f"Selected catalogue row: {rule.catalogue_row}")
    print(f"Expected catalogue count: {rule.expected_count}")
    print(f"Occurrences retrieved: {len(occurrences)}")
    print(f"Output: {args.output.resolve()}")

    if len(occurrences) != rule.expected_count:
        print(
            "WARNING: Retrieved occurrence count differs "
            "from the catalogue count. Check the input files, "
            "parser and Drain3 configuration."
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
