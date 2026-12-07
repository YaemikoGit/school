from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PhysicalLine:
    path: Path
    number: int
    text: str


def iter_log_lines(paths: Iterable[Path]) -> Iterator[PhysicalLine]:
    for path in paths:
        with path.open(encoding="utf-8", errors="replace") as stream:
            for number, line in enumerate(stream, 1):
                yield PhysicalLine(path, number, line.rstrip("\r\n"))
