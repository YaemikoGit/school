from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from collections.abc import Callable, Iterable, Iterator

from .header_parser import LogHeader, parse_header
from .reader import PhysicalLine

HeaderParser = Callable[[str], LogHeader | None]


@dataclass(frozen=True)
class LogRecord:
    start_path: Path
    end_path: Path
    start_line: int
    end_line: int
    header: LogHeader | None
    body: str
    anomaly: str | None = None


@dataclass
class _PendingMessage:
    start: PhysicalLine
    end: PhysicalLine
    header: LogHeader
    body_parts: list[str]

    @classmethod
    def from_line(cls, line: PhysicalLine, header: LogHeader) -> _PendingMessage:
        return cls(line, line, header, [header.body])

    def append(self, line: PhysicalLine) -> None:
        self.end = line
        self.body_parts.append(line.text)

    def to_record(self) -> LogRecord:
        return LogRecord(
            start_path=self.start.path,
            end_path=self.end.path,
            start_line=self.start.number,
            end_line=self.end.number,
            header=self.header,
            body="\n".join(self.body_parts),
        )


# note change here
def assemble_messages(lines: Iterable[PhysicalLine], header_parser: HeaderParser = parse_header) -> Iterator[LogRecord]:
    pending: _PendingMessage | None = None

    for line in lines:
        header = header_parser(line.text)
        if header is not None:
            if pending is not None:
                yield pending.to_record()
            pending = _PendingMessage.from_line(line, header)
            
        elif pending is None:
            
            yield LogRecord(
                start_path=line.path,
                end_path=line.path,
                start_line=line.number,
                end_line=line.number,
                header=None,
                body=line.text,
                anomaly="orphan_continuation",
            )
        else:
            pending.append(line)

    if pending is not None:
        yield pending.to_record()
