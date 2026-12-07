from __future__ import annotations

import re
from dataclasses import dataclass


HEADER = re.compile(
    r"^(?P<date>\d{2}-\d{2}-\d{4}) "
    r"(?P<time>\d{2}:\d{2}:\d{2}:\d{3})\t"
    r"\[(?P<thread>[^\]\t]*)\]\t(?P<state>[^\t]*)\t"
    r"\[(?P<level>[^\]\t]*)\]\t\[(?P<component>[^\]\t]*)\]\t"
    r"(?P<body>.*)$"
)


@dataclass(frozen=True)
class LogHeader:
    timestamp: str
    thread: str
    state: str
    level: str
    component: str
    body: str


def parse_header(text: str) -> LogHeader | None:
    match = HEADER.match(text)
    if match is None:
        return None

    fields = match.groupdict()
    return LogHeader(
        timestamp=f"{fields['date']} {fields['time']}",
        thread=fields["thread"],
        state=fields["state"],
        level=fields["level"],
        component=fields["component"],
        body=fields["body"],
    )
