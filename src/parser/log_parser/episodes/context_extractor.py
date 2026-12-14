"""Extract one candidate context window for each Stage 2 trigger occurrence.

This module intentionally does NOT merge nearby triggers into an incident.
Each trigger occurrence produces its own candidate episode. Windows may overlap;
those overlaps are recorded for later review.
"""
from __future__ import annotations

import argparse
import csv
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ..assembler import LogRecord, assemble_messages
from ..reader import iter_log_lines


@dataclass
class EpisodeRecord:
    episode_id: str
    trigger_occurrence_id: str
    record_order: int
    record_role: str
    feature_eligible: bool
    timestamp: str
    thread: str
    state: str
    level: str
    component: str
    start_line: int
    end_line: int
    message: str
    overlap_group_id: str = ""


@dataclass
class CandidateEpisode:
    episode_id: str
    trigger_occurrence_id: str
    source_file: str
    trigger_timestamp: str
    trigger_level: str
    trigger_component: str
    trigger_state: str
    trigger_template: str
    window_start_line: int
    window_end_line: int
    actual_start_line: int
    actual_end_line: int
    record_count: int
    pre_trigger_count: int
    trigger_count: int
    post_trigger_count: int
    pre_context_complete: bool
    post_context_complete: bool
    context_status: str
    overlap_group_id: str
    review_status: str = "PENDING"


def _read_trigger_rows(path: Path) -> list[dict[str, str]]:
    required = {
        "occurrence_id", "timestamp", "start_line", "end_line",
        "level", "component", "state", "template",
    }
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None:
            raise ValueError("Trigger occurrence CSV has no header row.")
        missing = required.difference(reader.fieldnames)
        if missing:
            raise ValueError(
                "Trigger occurrence CSV is missing columns: "
                + ", ".join(sorted(missing))
            )
        rows = list(reader)
    if not rows:
        raise ValueError("Trigger occurrence CSV contains no trigger rows.")
    return rows


def _interval_overlap_groups(episodes: list[CandidateEpisode]) -> dict[str, str]:
    """Return overlap-group IDs for windows that intersect (same source file).

    Connected overlapping windows receive the same OG### identifier. Windows
    are still kept as separate candidate episodes.
    """
    parent = list(range(len(episodes)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for i, left in enumerate(episodes):
        for j in range(i + 1, len(episodes)):
            right = episodes[j]
            same_file = left.source_file == right.source_file
            intersects = (
                left.window_start_line <= right.window_end_line
                and right.window_start_line <= left.window_end_line
            )
            if same_file and intersects:
                union(i, j)

    groups: dict[int, list[int]] = {}
    for i in range(len(episodes)):
        groups.setdefault(find(i), []).append(i)

    result: dict[str, str] = {}
    group_number = 0
    for indexes in groups.values():
        if len(indexes) < 2:
            continue
        group_number += 1
        group_id = f"OG{group_number:03d}"
        for index in indexes:
            result[episodes[index].episode_id] = group_id
    return result


def extract_context_windows(
    log_file: Path,
    trigger_rows: list[dict[str, str]],
    *,
    pre_lines: int = 100,
    post_lines: int = 30,
) -> tuple[list[CandidateEpisode], list[EpisodeRecord]]:
    if pre_lines < 0 or post_lines < 0:
        raise ValueError("Context window sizes must be non-negative.")

    records = list(assemble_messages(iter_log_lines([log_file])))
    physical_line_count = sum(
        1 for _ in log_file.open("r", encoding="utf-8", errors="replace")
    )

    # The Stage 2 start/end line references must identify assembled records.
    by_span: dict[tuple[int, int], LogRecord] = {
        (record.start_line, record.end_line): record
        for record in records
        if record.header is not None
    }

    episodes: list[CandidateEpisode] = []
    episode_records: list[EpisodeRecord] = []
    seen_trigger_spans: set[tuple[int, int]] = set()

    for index, trigger in enumerate(trigger_rows, start=1):
        source_value = (trigger.get("source_file") or "").strip()
        if source_value:
            source_basename = source_value.replace("\\", "/").rsplit("/", 1)[-1]
            if source_basename.casefold() != log_file.name.casefold():
                raise ValueError(
                    f"Trigger {trigger.get('occurrence_id')} belongs to "
                    f"{source_value}, not the supplied log file {log_file.name}. "
                    "Filter the Stage 2 CSV to this source file before running Stage 3."
                )
        try:
            trigger_start = int(trigger["start_line"])
            trigger_end = int(trigger["end_line"])
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"Invalid line reference for occurrence {trigger.get('occurrence_id')}"
            ) from exc

        span = (trigger_start, trigger_end)
        if span in seen_trigger_spans:
            raise ValueError(
                f"Duplicate trigger line reference in occurrence CSV: {span}"
            )
        seen_trigger_spans.add(span)

        trigger_record = by_span.get(span)
        if trigger_record is None:
            raise ValueError(
                f"Occurrence {trigger.get('occurrence_id')} at lines "
                f"{trigger_start}-{trigger_end} does not match an assembled "
                "record. Check that Stage 2 and Stage 3 use the same log file "
                "and parser version."
            )

        if trigger_record.header is None:
            raise ValueError(f"Trigger occurrence {trigger.get('occurrence_id')} has no parsed header.")

        window_start = max(1, trigger_start - pre_lines)
        window_end = min(physical_line_count, trigger_end + post_lines)

        # Include whole assembled records that intersect the physical-line window.
        selected = [
            record for record in records
            if record.end_line >= window_start
            and record.start_line <= window_end
        ]
        selected.sort(key=lambda record: (record.start_line, record.end_line))

        episode_id = f"E{index:04d}"
        pre_count = trigger_count = post_count = 0

        for order, record in enumerate(selected, start=1):
            header = record.header

            if (record.start_line, record.end_line) == span:
                role = "TRIGGER"
                trigger_count += 1
                feature_eligible = True
            elif record.end_line < trigger_start:
                role = "PRE_TRIGGER" if header is not None else "UNPARSED_CONTEXT"
                pre_count += 1
                feature_eligible = header is not None
            elif record.start_line > trigger_end:
                role = "POST_TRIGGER" if header is not None else "UNPARSED_CONTEXT"
                post_count += 1
                feature_eligible = False
            else:
                # A distinct assembled record should not straddle the trigger.
                # Keep it and classify based on which side its start line falls.
                if record.start_line < trigger_start:
                    role = "PRE_TRIGGER" if header is not None else "UNPARSED_CONTEXT"
                    pre_count += 1
                    feature_eligible = header is not None
                else:
                    role = "POST_TRIGGER" if header is not None else "UNPARSED_CONTEXT"
                    post_count += 1
                    feature_eligible = False

            episode_records.append(
                EpisodeRecord(
                    episode_id=episode_id,
                    trigger_occurrence_id=trigger.get("occurrence_id", f"T{index:05d}"),
                    record_order=order,
                    record_role=role,
                    feature_eligible=feature_eligible,
                    timestamp=header.timestamp if header is not None else "",
                    thread=header.thread if header is not None else "",
                    state=header.state.strip() if header is not None else "",
                    level=header.level if header is not None else "",
                    component=header.component if header is not None else "",
                    start_line=record.start_line,
                    end_line=record.end_line,
                    message=record.body,
                )
            )

        pre_complete = window_start == max(1, trigger_start - pre_lines) and trigger_start - pre_lines >= 1
        post_complete = trigger_end + post_lines <= physical_line_count
        if pre_complete and post_complete:
            context_status = "COMPLETE"
        elif not pre_complete and not post_complete:
            context_status = "PARTIAL_BOTH_EDGES"
        elif not pre_complete:
            context_status = "PARTIAL_PRE_CONTEXT"
        else:
            context_status = "PARTIAL_POST_CONTEXT"

        episodes.append(
            CandidateEpisode(
                episode_id=episode_id,
                trigger_occurrence_id=trigger.get("occurrence_id", f"T{index:05d}"),
                source_file=log_file.name,
                trigger_timestamp=trigger.get("timestamp", header.timestamp),
                trigger_level=trigger.get("level", header.level),
                trigger_component=trigger.get("component", header.component),
                trigger_state=trigger.get("state", header.state),
                trigger_template=trigger.get("template", ""),
                window_start_line=window_start,
                window_end_line=window_end,
                actual_start_line=min(r.start_line for r in selected),
                actual_end_line=max(r.end_line for r in selected),
                record_count=len(selected),
                pre_trigger_count=pre_count,
                trigger_count=trigger_count,
                post_trigger_count=post_count,
                pre_context_complete=pre_complete,
                post_context_complete=post_complete,
                context_status=context_status,
                overlap_group_id="",
            )
        )

    overlap_map = _interval_overlap_groups(episodes)
    episodes = [
        CandidateEpisode(**{**asdict(episode), "overlap_group_id": overlap_map.get(episode.episode_id, "")})
        for episode in episodes
    ]
    for item in episode_records:
        item.overlap_group_id = overlap_map.get(item.episode_id, "")

    return episodes, episode_records


def write_outputs(
    episodes: list[CandidateEpisode],
    records: list[EpisodeRecord],
    output_dir: Path,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)

    episode_rows = [asdict(item) for item in episodes]
    record_rows = [asdict(item) for item in records]

    episode_csv = output_dir / "candidate_episodes.csv"
    record_csv = output_dir / "candidate_episode_records.csv"
    json_path = output_dir / "candidate_episodes.json"

    episode_fields = list(CandidateEpisode.__dataclass_fields__)
    record_fields = list(EpisodeRecord.__dataclass_fields__)

    with episode_csv.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=episode_fields)
        writer.writeheader()
        writer.writerows(episode_rows)

    with record_csv.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=record_fields)
        writer.writeheader()
        writer.writerows(record_rows)

    payload: list[dict[str, Any]] = []
    records_by_episode: dict[str, list[dict[str, Any]]] = {}
    for row in record_rows:
        records_by_episode.setdefault(row["episode_id"], []).append(row)
    for row in episode_rows:
        payload.append({**row, "records": records_by_episode.get(row["episode_id"], [])})

    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"Candidate episodes: {len(episodes)}")
    print(f"Episode records: {len(records)}")
    print(f"CSV: {episode_csv}")
    print(f"Records CSV: {record_csv}")
    print(f"JSON: {json_path}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Create one context-window candidate episode per trigger occurrence."
    )
    parser.add_argument("log_file", type=Path, help="Same sanitised .log file used for Stage 2")
    parser.add_argument("--triggers", type=Path, required=True, help="Stage 2 trigger_occurrences.csv")
    parser.add_argument("--output-dir", type=Path, default=Path("data/episodes/context_windows"))
    parser.add_argument("--pre-lines", type=int, default=100)
    parser.add_argument("--post-lines", type=int, default=30)
    args = parser.parse_args()

    if not args.log_file.is_file():
        parser.error(f"Log file does not exist: {args.log_file}")
    if not args.triggers.is_file():
        parser.error(f"Trigger CSV does not exist: {args.triggers}")

    try:
        trigger_rows = _read_trigger_rows(args.triggers)
        episodes, records = extract_context_windows(
            args.log_file,
            trigger_rows,
            pre_lines=args.pre_lines,
            post_lines=args.post_lines,
        )
        write_outputs(episodes, records, args.output_dir)
    except (OSError, ValueError) as error:
        parser.error(str(error))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
