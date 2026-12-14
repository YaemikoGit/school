"""Rule-based candidate episode extraction for the initial PRISM prototype.

This is an exploratory grouping heuristic, not a validated incident detector.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path
from typing import Iterable

from ..assembler import LogRecord, assemble_messages
from ..reader import iter_log_lines

TIMESTAMP_FORMAT = "%d-%m-%Y %H:%M:%S:%f"
RECOVERY_PATTERN = re.compile(r"\b(recover(ed|y)?|restored|resumed|connected)\b", re.IGNORECASE)


@dataclass
class EpisodeRecord:
    """One assembled log record retained inside a candidate episode."""

    episode_id: str
    record_order: int
    record_role: str
    timestamp: str
    source_file: str
    start_line: int
    end_line: int
    thread: str
    state: str
    level: str
    component: str
    message: str


@dataclass
class Episode:
    episode_id: str
    source_file: str
    start_time: str
    end_time: str
    duration_seconds: float
    main_component: str
    main_state: str
    trigger_level: str
    trigger_messages: list[str]
    related_messages: list[str]
    record_count: int
    trigger_count: int
    recovery_detected: bool
    recovery_message: str
    start_line: int
    end_line: int
    review_status: str = "PENDING"
    root_cause: str = "UNCONFIRMED"
    # Detailed records are exported separately to candidate_episode_records.csv.
    episode_records: list[EpisodeRecord] = field(default_factory=list)


def _timestamp(record: LogRecord) -> datetime | None:
    if record.header is None:
        return None
    try:
        return datetime.strptime(record.header.timestamp, TIMESTAMP_FORMAT)
    except ValueError:
        return None


def _is_trigger(record: LogRecord, trigger_levels: set[str]) -> bool:
    return bool(record.header and record.header.level.casefold() in trigger_levels)


def _is_recovery(record: LogRecord) -> bool:
    return bool(record.header and RECOVERY_PATTERN.search(record.body))


def _record_summary(record: LogRecord) -> str:
    if record.header is None:
        return record.body.strip()
    h = record.header
    return f"[{h.level}] [{h.component}] [{h.state}] {h.body.strip()}"


def _make_episode(
    records: list[LogRecord],
    episode_number: int,
    recovery: LogRecord | None,
    trigger_levels: set[str],
) -> Episode:
    triggers = [r for r in records if _is_trigger(r, trigger_levels)]
    first_time = _timestamp(records[0])
    last_record = recovery or records[-1]
    last_time = _timestamp(last_record)
    first_header = next(r.header for r in triggers if r.header is not None)
    assert first_time is not None and last_time is not None

    episode_id = f"E{episode_number:03d}"
    episode_members = list(records)
    if recovery is not None:
        episode_members.append(recovery)

    detailed_records: list[EpisodeRecord] = []
    for order, record in enumerate(episode_members, start=1):
        header = record.header
        timestamp = _timestamp(record)
        if record is recovery:
            role = "RECOVERY"
        elif _is_trigger(record, trigger_levels):
            role = "TRIGGER"
        else:
            role = "RELATED"

        detailed_records.append(
            EpisodeRecord(
                episode_id=episode_id,
                record_order=order,
                record_role=role,
                timestamp=timestamp.isoformat(sep=" ") if timestamp else "",
                source_file=str(record.start_path),
                start_line=record.start_line,
                end_line=record.end_line,
                thread=header.thread if header else "",
                state=header.state if header else "",
                level=header.level if header else "",
                component=header.component if header else "",
                message=record.body,
            )
        )

    return Episode(
        episode_id=episode_id,
        source_file=str(records[0].start_path.name),
        start_time=first_time.isoformat(sep=" "),
        end_time=last_time.isoformat(sep=" "),
        duration_seconds=round((last_time - first_time).total_seconds(), 3),
        main_component=first_header.component,
        main_state=first_header.state,
        trigger_level=first_header.level,
        trigger_messages=[_record_summary(r) for r in triggers],
        related_messages=[_record_summary(r) for r in records if r not in triggers],
        record_count=len(episode_members),
        trigger_count=len(triggers),
        recovery_detected=recovery is not None,
        recovery_message=_record_summary(recovery) if recovery else "",
        start_line=episode_members[0].start_line,
        end_line=episode_members[-1].end_line,
        episode_records=detailed_records,
    )


def extract_candidate_episodes(
    records: Iterable[LogRecord],
    *,
    max_trigger_gap_seconds: int = 120,
    trigger_levels: tuple[str, ...] = ("error", "critical", "fatal"),
) -> list[Episode]:
    """Group nearby trigger records when their operational state matches.

    Non-trigger records between triggers are retained. A recovery message closes
    the active candidate. A trigger gap greater than the configured threshold,
    or an operational-state change, starts a new candidate.
    """
    levels = {level.casefold() for level in trigger_levels}
    valid = [(r, _timestamp(r)) for r in records if r.header is not None and _timestamp(r)]
    episodes: list[Episode] = []
    active: list[LogRecord] = []
    last_trigger_time: datetime | None = None
    last_trigger_key: str | None = None

    def flush(recovery: LogRecord | None = None) -> None:
        nonlocal active, last_trigger_time, last_trigger_key
        if active:
            episodes.append(_make_episode(active, len(episodes) + 1, recovery, levels))
        active = []
        last_trigger_time = None
        last_trigger_key = None

    for record, timestamp in valid:
        assert timestamp is not None and record.header is not None
        if not active:
            if _is_trigger(record, levels):
                active = [record]
                last_trigger_time = timestamp
                last_trigger_key = record.header.state
            continue

        if _is_recovery(record):
            flush(record)
            continue

        if _is_trigger(record, levels):
            key = record.header.state
            gap = (timestamp - last_trigger_time).total_seconds() if last_trigger_time else 0
            if key != last_trigger_key or gap < 0 or gap > max_trigger_gap_seconds:
                flush()
                active = [record]
            else:
                active.append(record)
            last_trigger_time = timestamp
            last_trigger_key = key
        else:
            active.append(record)

    flush()
    return episodes


def write_outputs(
    episodes: list[Episode],
    output_dir: Path,
) -> tuple[Path, Path, Path]:
    """Write episode summaries, JSON detail, and one-row-per-record CSV."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "candidate_episodes.json"
    csv_path = output_dir / "candidate_episodes.csv"
    records_csv_path = output_dir / "candidate_episode_records.csv"

    # JSON retains both the episode summary and its nested record details.
    payload = [asdict(episode) for episode in episodes]
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    # Keep the summary CSV at one row per episode.
    summary_fields = [
        item.name for item in fields(Episode)
        if item.name != "episode_records"
    ]
    with csv_path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=summary_fields)
        writer.writeheader()
        for episode in episodes:
            row = asdict(episode)
            row.pop("episode_records", None)
            row["trigger_messages"] = " | ".join(row["trigger_messages"])
            row["related_messages"] = " | ".join(row["related_messages"])
            writer.writerow(row)

    # Detailed CSV: one row for each assembled record in each episode.
    record_fields = [
        "episode_id",
        "record_order",
        "record_role",
        "timestamp",
        "source_file",
        "start_line",
        "end_line",
        "thread",
        "state",
        "level",
        "component",
        "message",
    ]
    with records_csv_path.open(
        "w", newline="", encoding="utf-8-sig"
    ) as stream:
        writer = csv.DictWriter(stream, fieldnames=record_fields)
        writer.writeheader()
        for episode in episodes:
            for record in episode.episode_records:
                writer.writerow(asdict(record))

    return csv_path, json_path, records_csv_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract provisional diagnostic episodes from parsed logs.")
    parser.add_argument("log_file", type=Path, help="Input log file using the repository's tab-separated header format")
    parser.add_argument("--output-dir", type=Path, default=Path("data/episodes"))
    parser.add_argument("--max-trigger-gap", type=int, default=120, help="Maximum seconds between triggers to keep them in one episode")
    args = parser.parse_args()
    if not args.log_file.is_file():
        parser.error(f"Input file does not exist: {args.log_file}")
    records = list(assemble_messages(iter_log_lines([args.log_file])))
    episodes = extract_candidate_episodes(records, max_trigger_gap_seconds=args.max_trigger_gap)
    csv_path, json_path, records_csv_path = write_outputs(episodes, args.output_dir)
    print(f"Parsed records: {len(records)}")
    print(f"Candidate episodes: {len(episodes)}")
    print(f"CSV: {csv_path}")
    print(f"JSON: {json_path}")
    print(f"Episode records CSV: {records_csv_path}")


if __name__ == "__main__":
    main()
