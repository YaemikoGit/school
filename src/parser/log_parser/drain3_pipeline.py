from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from drain3 import TemplateMiner
from drain3.drain import LogCluster
from drain3.file_persistence import FilePersistence
from drain3.masking import MaskingInstruction
from drain3.template_miner_config import TemplateMinerConfig

from .assembler import LogRecord


@dataclass(frozen=True)
class RecordMatch:
    record: LogRecord
    cluster_id: int | None
    cluster_size: int | None
    template: str | None
    status: str


def _create_config() -> TemplateMinerConfig:
    config = TemplateMinerConfig()
    config.masking_instructions = [
        MaskingInstruction(
            r"(?<=Property: CurrentSiteCounters data: ).+",
            "CURRENT_SITE_COUNTERS",
        ),
        MaskingInstruction(
            r"(?<=Property: ConsolidatedSiteCounters data: ).+",
            "CONSOLIDATED_SITE_COUNTERS",
        ),
        MaskingInstruction(
            r"(?<=Property: CurrentLotStatistics data: ).+",
            "CURRENT_LOT_STATS",
        ),
        MaskingInstruction(
            r"(?<=Property: ConsolidatedLotStatistics data: ).+",
            "CONSOLIDATED_LOT_STATS",
        ),
        MaskingInstruction(
            r"\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b",
            "GUID",
        ),
        MaskingInstruction(
            r"\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}"
            r"(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})\b",
            "ISO_TIMESTAMP",
        ),
        MaskingInstruction(
            r"(?<=ipaddress\|)"
            r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)"
            r"(?:\.(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}",
            "IP_ADDRESS",
        ),
        MaskingInstruction(
            r"(?<=took: )\d+(?:\.\d+)?(?= ms\b)",
            "DURATION_MS",
        ),
        MaskingInstruction(r"(?<=tid=)\d+", "TID"),
        MaskingInstruction(r"(?<=deviceId=)\d+", "DEVICE_ID"),
        MaskingInstruction(
            r"(?<![A-Za-z0-9.-])[-+]?\d+(?:\.\d+)?(?![A-Za-z0-9.-])",
            "NUMBER",
        ),
    ]
    return config


def learn_templates(records: Iterable[LogRecord], state_path: Path) -> int:
    if state_path.exists():
        raise FileExistsError(f"Drain3 state file already exists: {state_path}")

    miner = TemplateMiner(
        persistence_handler=FilePersistence(str(state_path)),
        config=_create_config(),
    )
    learned_count = 0
    for record in records:
        if record.header is None:
            continue
        miner.add_log_message(record.body)
        learned_count += 1

    miner.save_state("learning complete")
    return learned_count


def match_records(
    records: Iterable[LogRecord], state_path: Path
) -> Iterator[RecordMatch]:
    if not state_path.is_file():
        raise FileNotFoundError(f"Drain3 state file not found: {state_path}")

    miner = TemplateMiner(
        persistence_handler=FilePersistence(str(state_path)),
        config=_create_config(),
    )
    for record in records:
        if record.header is None:
            yield RecordMatch(
                record=record,
                cluster_id=None,
                cluster_size=None,
                template=None,
                status=record.anomaly or "orphan_continuation",
            )
            continue

        cluster: LogCluster | None = miner.match(
            record.body, full_search_strategy="fallback"
        )
        if cluster is None:
            yield RecordMatch(record, None, None, None, "unmatched")
        else:
            yield RecordMatch(
                record,
                cluster.cluster_id,
                cluster.size,
                cluster.get_template(),
                "matched",
            )
