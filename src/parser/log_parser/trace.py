from __future__ import annotations

import csv
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from .assembler import LogRecord, assemble_messages
from .drain3_pipeline import (
    RecordMatch,
    learn_templates,
    match_records,
)
from .reader import iter_log_lines
from .main import get_project_root


@dataclass(frozen=True)
class CatalogueEntry:
    row_number: int
    count: int
    level: str
    component: str
    cluster_id: int
    template: str


@dataclass(frozen=True)
class TraceFileResult:
    source_path: Path
    start_line: int
    end_line: int
    output_path: Path
    context_record_count: int
    window_start: datetime
    window_end: datetime
    file_covers_window_start: bool
    timestamp_reversals: tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class TraceBatchResult:
    catalogue_count: int
    match_count: int
    learned_message_count: int
    output_dir: Path
    traces: tuple[TraceFileResult, ...]

    @property
    def count_mismatch(self) -> bool:
        return self.catalogue_count != self.match_count


def load_catalogue_entry(
    catalogue_path: Path,
    *,
    row_number: int,
) -> CatalogueEntry:
    if row_number < 1:
        raise ValueError("Catalogue data-row number must be a positive integer.")

    required_fields = {
        "count",
        "level",
        "component",
        "cluster_id",
        "match_status",
        "template",
    }
    with catalogue_path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None or not required_fields.issubset(reader.fieldnames):
            missing = required_fields.difference(reader.fieldnames or [])
            raise ValueError(
                f"Catalogue CSV is missing required columns: {', '.join(sorted(missing))}"
            )
        row = next(
            (record for number, record in enumerate(reader, 1) if number == row_number),
            None,
        )

    if row is None:
        raise LookupError(
            f"Catalogue has no data row {row_number}; numbering starts after the header."
        )
    if (row["match_status"] or "").strip() != "matched":
        raise ValueError(f"Catalogue data row {row_number} is not a matched template.")

    try:
        count = int(row["count"])
        cluster_id = int(row["cluster_id"])
    except (TypeError, ValueError) as error:
        raise ValueError(
            f"Catalogue data row {row_number} has an invalid count or cluster ID."
        ) from error

    level = (row["level"] or "").strip()
    component = (row["component"] or "").strip()
    template = row["template"] or ""
    if not level or not component or not template:
        raise ValueError(
            f"Catalogue data row {row_number} must include level, component, and template."
        )

    return CatalogueEntry(
        row_number=row_number,
        count=count,
        level=level,
        component=component,
        cluster_id=cluster_id,
        template=template,
    )


def write_template_traces(
    log_dir: Path,
    entry: CatalogueEntry,
    *,
    output_dir: Path | None = None,
) -> TraceBatchResult:
    log_dir = log_dir.resolve()
    if not log_dir.is_dir():
        raise NotADirectoryError(f"Log directory does not exist: {log_dir}")

    files = sorted(log_dir.glob("*.log"))
    if not files:
        raise FileNotFoundError(f"No .log files found in: {log_dir}")

    if output_dir is None:
        output_dir = get_project_root() / "trace-log"
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    if not output_dir.is_dir():
        raise NotADirectoryError(f"Trace output path is not a directory: {output_dir}")

    with TemporaryDirectory(prefix="prism-trace-") as temp_dir:
        state_path = Path(temp_dir) / "drain3.state"
        learned_count = learn_templates(_iter_file_records(files), state_path)
        occurrences = [
            result
            for result in match_records(_iter_file_records(files), state_path)
            if _matches_entry(result, entry)
        ]

    traces = tuple(
        _write_occurrence_trace(
            occurrence,
            entry=entry,
            occurrence_index=index,
            occurrence_count=len(occurrences),
            files=files,
            learned_count=learned_count,
            output_dir=output_dir,
            log_root=log_dir.parent,
        )
        for index, occurrence in enumerate(occurrences, 1)
    )

    return TraceBatchResult(
        catalogue_count=entry.count,
        match_count=len(occurrences),
        learned_message_count=learned_count,
        output_dir=output_dir,
        traces=traces,
    )


def _iter_file_records(files: list[Path]) -> Iterator[LogRecord]:
    for path in files:
        yield from assemble_messages(iter_log_lines([path]))


def _matches_entry(result: RecordMatch, entry: CatalogueEntry) -> bool:
    header = result.record.header
    return (
        result.status == "matched"
        and header is not None
        and header.level.strip() == entry.level
        and header.component.strip() == entry.component
        and result.template == entry.template
    )


def _write_occurrence_trace(
    occurrence: RecordMatch,
    *,
    entry: CatalogueEntry,
    occurrence_index: int,
    occurrence_count: int,
    files: list[Path],
    learned_count: int,
    output_dir: Path,
    log_root: Path,
) -> TraceFileResult:
    trigger = occurrence.record
    header = trigger.header
    if header is None:
        raise ValueError("Matched trigger record has no parsed header.")

    prior_records = _read_records_through(trigger.start_path, trigger.start_line)
    trigger_time = _parse_timestamp(header.timestamp)
    window_start = trigger_time - timedelta(minutes=5)
    timed_records = [
        (record, _parse_timestamp(record.header.timestamp))
        for record in prior_records
        if record.header is not None
    ]
    context = [
        (record, timestamp)
        for record, timestamp in timed_records
        if window_start <= timestamp <= trigger_time
    ]
    if not any(record.start_line == trigger.start_line for record, _ in context):
        raise ValueError(
            f"Trigger at {trigger.start_path}:{trigger.start_line} "
            "is not in its five-minute context window."
        )

    first_timestamp = timed_records[0][1] if timed_records else None
    file_covers_window_start = (
        first_timestamp is not None and first_timestamp <= window_start
    )
    timestamp_reversals = tuple(
        (previous.start_line, current.start_line)
        for (previous, previous_time), (current, current_time) in zip(
            timed_records, timed_records[1:]
        )
        if current_time < previous_time
        and (
            window_start <= previous_time <= trigger_time
            or window_start <= current_time <= trigger_time
        )
    )

    output_path = _occurrence_output_path(
        output_dir,
        trigger.start_path,
        trigger.start_line,
        trigger.end_line,
    )
    rendered = _render_trace(
        entry=entry,
        occurrence=occurrence,
        occurrence_index=occurrence_index,
        occurrence_count=occurrence_count,
        files=files,
        learned_count=learned_count,
        context=context,
        window_start=window_start,
        file_covers_window_start=file_covers_window_start,
        timestamp_reversals=timestamp_reversals,
        log_root=log_root,
        raw_lines=_read_physical_lines(
            trigger.start_path,
            trigger.start_line,
            trigger.end_line,
        ),
    )
    with output_path.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(rendered)

    return TraceFileResult(
        source_path=trigger.start_path,
        start_line=trigger.start_line,
        end_line=trigger.end_line,
        output_path=output_path,
        context_record_count=len(context),
        window_start=window_start,
        window_end=trigger_time,
        file_covers_window_start=file_covers_window_start,
        timestamp_reversals=timestamp_reversals,
    )


def _read_records_through(path: Path, target_start_line: int) -> list[LogRecord]:
    prior_records: list[LogRecord] = []
    for record in assemble_messages(iter_log_lines([path])):
        prior_records.append(record)
        if record.start_line == target_start_line:
            return prior_records
    raise LookupError(
        f"No assembled message starts at line {target_start_line} in {path}."
    )


def _occurrence_output_path(
    output_dir: Path,
    source_path: Path,
    start_line: int,
    end_line: int,
) -> Path:
    output_path = output_dir / (
        f"{source_path.stem}-line-{start_line}-{end_line}.txt"
    )
    # To preserve every run, replace the previous assignment with:
    # output_path = output_dir / (
    #     f"{source_path.stem}-line-{start_line}-{end_line}-"
    #     f"{datetime.now():%Y%m%d-%H%M%S}.txt"
    # )
    return output_path


def _parse_timestamp(timestamp: str) -> datetime:
    return datetime.strptime(timestamp, "%d-%m-%Y %H:%M:%S:%f")


def _read_physical_lines(
    path: Path,
    start_line: int,
    end_line: int,
) -> list[tuple[int, str]]:
    selected: list[tuple[int, str]] = []
    with path.open(encoding="utf-8", errors="replace") as stream:
        for line_number, line in enumerate(stream, 1):
            if line_number > end_line:
                break
            if line_number >= start_line:
                selected.append((line_number, line.rstrip("\r\n")))

    if len(selected) != end_line - start_line + 1:
        raise ValueError(
            f"Could not read all physical lines for {path}:{start_line}-{end_line}."
        )
    return selected


def _render_trace(
    *,
    entry: CatalogueEntry,
    occurrence: RecordMatch,
    occurrence_index: int,
    occurrence_count: int,
    files: list[Path],
    learned_count: int,
    context: list[tuple[LogRecord, datetime]],
    window_start: datetime,
    file_covers_window_start: bool,
    timestamp_reversals: tuple[tuple[int, int], ...],
    log_root: Path,
    raw_lines: list[tuple[int, str]],
) -> str:
    record = occurrence.record
    header = record.header
    if header is None:
        raise ValueError("Matched trigger record has no parsed header.")

    coverage = (
        "the file begins before the window"
        if file_covers_window_start
        else "incomplete: the file begins after the window start"
    )
    reversal_note = (
        f"timestamp reversals at line pairs {timestamp_reversals}"
        if timestamp_reversals
        else "no timestamp reversals were detected within it"
    )
    lines = [
        "PRISM template occurrence trace",
        "===============================",
        f"Catalogue data row: {entry.row_number}",
        f"Catalogue count: {entry.count}",
        f"Occurrences found in this run: {occurrence_count}",
        f"Occurrence: {occurrence_index} of {occurrence_count}",
        (
            f"Selected row: level={entry.level} | component={entry.component} "
            f"| catalogue cluster_id={entry.cluster_id}"
        ),
        f"Template: {entry.template}",
        (
            f"Drain3 training input: {len(files)} ordered log files; "
            f"{learned_count} assembled messages learned"
        ),
        (
            "Matching: Drain3 matched using the reproduced state; "
            "cluster_id is recorded only as run-local metadata."
        ),
        "",
        "Trigger occurrence",
        "------------------",
        (
            f"Source: {_display_path(record.start_path, log_root)}:"
            f"{record.start_line}-{record.end_line}"
        ),
        f"Timestamp: {header.timestamp}",
        f"Level/component: {header.level} / {header.component}",
        f"Run-local cluster_id: {occurrence.cluster_id}",
        "Assembled body:",
        record.body,
        "Raw physical line(s):",
    ]
    lines.extend(f"{line_number}: {line}" for line_number, line in raw_lines)
    lines.extend(
        [
            "",
            "Same-file context window",
            "-----------------------",
            (
                f"Window: [{window_start.strftime('%d-%m-%Y %H:%M:%S:%f')}, "
                f"{header.timestamp}]"
            ),
            f"Source file: {_display_path(record.start_path, log_root)}",
            f"Coverage check: {coverage}; {reversal_note}.",
            (
                "Scope note: context is limited to this log file; session continuity "
                "within the file is not independently verified."
            ),
            f"Assembled records included (including trigger): {len(context)}",
            "",
        ]
    )

    for context_record, _ in context:
        context_header = context_record.header
        if context_header is None:
            continue
        lines.extend(
            [
                (
                    f"[{_display_path(context_record.start_path, log_root)}:"
                    f"{context_record.start_line}-{context_record.end_line}] "
                    f"{context_header.timestamp} | {context_header.level} "
                    f"| {context_header.component}"
                ),
                context_record.body,
                "",
            ]
        )

    return "\n".join(lines) + "\n"


def _display_path(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)
