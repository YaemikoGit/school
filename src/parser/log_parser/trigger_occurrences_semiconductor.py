"""Export individual trigger occurrences for the original PRISM log format.

Use this for the sanitised semiconductor logs parsed by header_parser.parse_header.
It deliberately does not use the OpenStack adapter.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Iterator

from src.parser.log_parser.assembler import LogRecord, assemble_messages
from src.parser.log_parser.drain3_pipeline import learn_templates, match_records
from src.parser.log_parser.reader import iter_log_lines


@dataclass(frozen=True)
class TriggerRule:
    row_number: int
    expected_count: int
    state: str
    level: str
    component: str
    catalogue_cluster_id: str
    template: str


def iter_records(files: list[Path]) -> Iterator[LogRecord]:
    # The sanitised semiconductor format uses the repository's original parser.
    for path in files:
        yield from assemble_messages(iter_log_lines([path]))


def load_rules(catalogue_path: Path, row_numbers: list[int]) -> list[TriggerRule]:
    required = {"count", "state", "level", "component", "cluster_id", "match_status", "template"}
    with catalogue_path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None:
            raise ValueError("Catalogue has no header row.")
        missing = required.difference(reader.fieldnames)
        if missing:
            raise ValueError("Catalogue is missing columns: " + ", ".join(sorted(missing)))
        rows = list(reader)

    rules: list[TriggerRule] = []
    for row_number in row_numbers:
        if row_number < 1 or row_number > len(rows):
            raise ValueError(f"Catalogue data row {row_number} does not exist.")
        row = rows[row_number - 1]
        if (row.get("match_status") or "").strip().casefold() != "matched":
            raise ValueError(f"Catalogue row {row_number} is not marked matched.")

        state = (row.get("state") or "").strip()
        level = (row.get("level") or "").strip()
        component = (row.get("component") or "").strip()
        template = row.get("template") or ""
        if not level or not component or not template.strip():
            raise ValueError(
                f"Catalogue row {row_number} needs non-empty level, component and template."
            )
        try:
            expected_count = int(row["count"])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Catalogue row {row_number} has an invalid count.") from exc

        rules.append(TriggerRule(
            row_number=row_number,
            expected_count=expected_count,
            state=state,
            level=level,
            component=component,
            catalogue_cluster_id=(row.get("cluster_id") or "").strip(),
            template=template,
        ))

    return rules


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Export individual trigger occurrences from sanitised semiconductor logs."
    )
    parser.add_argument("--log-dir", type=Path, required=True,
                   help="Directory containing the sanitised .log files (non-recursive).")
    parser.add_argument("--catalogue", type=Path, required=True,
                   help="Catalogue generated from the same sanitised log batch.")
    parser.add_argument("--catalogue-row", type=int, action="append", required=True,
                   help="1-based catalogue data row. Repeat to select multiple patterns.")
    parser.add_argument("--output", type=Path, required=True,
                   help="Destination trigger_occurrences.csv path.")
    args = parser.parse_args()

    if not args.log_dir.is_dir():
        parser.error(f"Log directory does not exist: {args.log_dir}")
    if not args.catalogue.is_file():
        parser.error(f"Catalogue does not exist: {args.catalogue}")

    files = sorted(args.log_dir.glob("*.log"))
    if not files:
        parser.error(f"No .log files found directly in {args.log_dir}")

    try:
        rules = load_rules(args.catalogue, args.catalogue_row)
        if len({r.row_number for r in rules}) != len(rules):
            raise ValueError("Do not specify the same catalogue row more than once.")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    # Same set of files, original parser, and Drain3 configuration are used for
    # learning and matching. The saved state is temporary and local to this run.
    all_occurrences: list[dict[str, object]] = []
    learned_count = 0
    with TemporaryDirectory(prefix="prism-semiconductor-triggers-") as temp_dir:
        state_path = Path(temp_dir) / "drain3.state"
        learned_count = learn_templates(iter_records(files), state_path)

        for result in match_records(iter_records(files), state_path):
            record = result.record
            header = record.header
            if result.status != "matched" or header is None or result.template is None:
                continue

            for rule in rules:
                # Match against the selected catalogue row. State is included
                # because the catalogue summary separates rows by operational state.
                if header.level.strip().casefold() != rule.level.casefold():
                    continue
                if header.component.strip() != rule.component:
                    continue
                if rule.state and header.state.strip() != rule.state:
                    continue
                if result.template != rule.template:
                    continue

                all_occurrences.append({
                    "occurrence_id": "",  # assigned after sorting
                    "catalogue_row": rule.row_number,
                    "timestamp": header.timestamp,
                    "source_file": str(record.start_path.resolve()),
                    "start_line": record.start_line,
                    "end_line": record.end_line,
                    "level": header.level.strip(),
                    "component": header.component.strip(),
                    "state": header.state.strip(),
                    "catalogue_cluster_id": rule.catalogue_cluster_id,
                    "matched_cluster_id": result.cluster_id,
                    "template": result.template,
                    "message": record.body,
                })

    all_occurrences.sort(key=lambda row: (
        str(row["source_file"]), int(row["start_line"]), int(row["catalogue_row"])
    ))
    for index, row in enumerate(all_occurrences, start=1):
        row["occurrence_id"] = f"T{index:05d}"

    args.output.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "occurrence_id", "catalogue_row", "timestamp", "source_file",
        "start_line", "end_line", "level", "component", "state",
        "catalogue_cluster_id", "matched_cluster_id", "template", "message",
    ]
    with args.output.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(all_occurrences)

    counts_by_row = {rule.row_number: 0 for rule in rules}
    for row in all_occurrences:
        counts_by_row[int(row["catalogue_row"])] += 1

    print(f"Files analyzed: {len(files)}")
    print(f"Assembled messages learned: {learned_count}")
    print(f"Selected catalogue rows: {', '.join(map(str, args.catalogue_row))}")
    print(f"Total trigger occurrences exported: {len(all_occurrences)}")
    for rule in rules:
        actual = counts_by_row[rule.row_number]
        print(
            f"Row {rule.row_number}: catalogue count={rule.expected_count}, "
            f"occurrences found={actual}"
        )
        if actual != rule.expected_count:
            print(
                "  WARNING: count mismatch; confirm the catalogue and occurrence "
                "run use exactly the same log files and parser/Drain3 configuration."
            )
    print(f"CSV saved: {args.output.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
