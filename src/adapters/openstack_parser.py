
from __future__ import annotations

import re

from src.parser.log_parser.header_parser import LogHeader


OPENSTACK_HEADER_PATTERN = re.compile(
    r"^(?:(?P<file_prefix>\S+)\s+)?"
    r"(?P<timestamp>\d{4}-\d{2}-\d{2}\s+"
    r"\d{2}:\d{2}:\d{2}\.\d+)\s+"
    r"(?P<process_id>\d+)\s+"
    r"(?P<level>DEBUG|INFO|WARNING|ERROR|CRITICAL|FATAL)\s+"
    r"(?P<component>\S+)"
    r"(?:\s+\[(?P<context>.*?)\])?"
    r"\s*(?P<message>.*)$"
)


def parse_openstack_header(text: str) -> LogHeader | None:
    match = OPENSTACK_HEADER_PATTERN.match(text.rstrip())

    if not match:
        return None

    context = match.group("context")
    message = match.group("message")

    # Preserve request or instance context as part of the message body.
    if context:
        body = f"[{context}] {message}"
    else:
        body = message

    return LogHeader(
        timestamp=match.group("timestamp"),
        thread=match.group("process_id"),
        state="",
        level=match.group("level"),
        component=match.group("component"),
        body=body,
    )
