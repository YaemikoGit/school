from __future__ import annotations

import csv
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

from .drain3_pipeline import RecordMatch


FIELDNAMES = (
    "count",
    "state",
    "level",
    "component",
    "cluster_id",
    "match_status",
    "template",
)

LEVEL_ORDER = {
    "critical": 0,
    "fatal": 0,
    "error": 1,
    "warning": 2,
    "information": 3,
    "debug": 4,
    "trace": 5,
}


def write_template_summary(matches: Iterable[RecordMatch], output_path: Path) -> int:
    counts: Counter[tuple[str, str, int | None, str, str, str]] = Counter()
    for result in matches:
        header = result.record.header
        level = header.level.strip() if header else ""
        component = header.component.strip() if header else ""
        state = header.state.strip() if header else ""
        counts[
            (
                level,
                component,
                result.cluster_id,
                result.status,
                result.template or "",
                state,
            )
        ] += 1

    ordered = sorted(
        counts.items(),
        key=lambda item: (
            LEVEL_ORDER.get(item[0][0].casefold(), len(LEVEL_ORDER)),
            -item[1],
            item[0][0],
            item[0][1],
            item[0][4],
            item[0][3],
            item[0][5],
        ),
    )
    with output_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDNAMES)
        writer.writeheader()
        for (level, component, cluster_id, status, template, state), count in ordered:
            writer.writerow(
                {
                    "count": count,
                    "level": level,
                    "component": component,
                    "cluster_id": cluster_id if cluster_id is not None else "",
                    "match_status": status,
                    "template": template,
                    "state": state,
                }
            )
    return len(ordered)
