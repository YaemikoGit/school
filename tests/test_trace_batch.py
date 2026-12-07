from __future__ import annotations

import csv
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from src.parser.log_parser.assembler import assemble_messages
from src.parser.log_parser.csv_writer import write_template_summary
from src.parser.log_parser.drain3_pipeline import learn_templates, match_records
from src.parser.log_parser.reader import iter_log_lines
from src.parser.log_parser.trace import (
    load_catalogue_entry,
    write_template_traces,
)


class BatchTraceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        temp_dir = tempfile.TemporaryDirectory(prefix="prism-trace-tests-")
        cls.addClassCleanup(temp_dir.cleanup)
        cls.root = Path(temp_dir.name)
        cls.log_dir = cls.root / "Logs"
        cls.log_dir.mkdir()
        cls.first_log = cls.log_dir / "a.log"
        cls.second_log = cls.log_dir / "b.log"
        cls.first_log.write_text(
            "\n".join(
                [
                    cls._line("12-11-2026 10:00:00:000", "Information", "Setup A"),
                    cls._line("12-11-2026 10:01:00:000", "Error", "Failed with code 123"),
                    "  at Handler",
                    cls._line("12-11-2026 10:02:00:000", "Error", "Failed with code 456"),
                    "  at Handler",
                    cls._line("12-11-2026 10:03:00:000", "Error", "Failed with code 789"),
                    "  at Handler",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        cls.second_log.write_text(
            "\n".join(
                [
                    cls._line("12-11-2026 09:59:00:000", "Information", "Setup B"),
                    cls._line("12-11-2026 10:04:00:000", "Error", "Failed with code 987"),
                    "  at Handler",
                ]
            )
            + "\n",
            encoding="utf-8",
        )

        files = sorted(cls.log_dir.glob("*.log"))
        cls.state_path = cls.root / "drain3.state"
        learn_templates(
            assemble_messages(iter_log_lines(files)),
            cls.state_path,
        )
        cls.catalogue_path = cls.root / "template-summary.csv"
        write_template_summary(
            match_records(assemble_messages(iter_log_lines(files)), cls.state_path),
            cls.catalogue_path,
        )

    @staticmethod
    def _line(timestamp: str, level: str, body: str) -> str:
        date, time = timestamp.split(" ")
        return (
            f"{date} {time}\t[1]\tRUN\t[{level}]\t[Test.Component]\t{body}"
        )

    def _entry(self, *, count: int | None = None):
        entry = load_catalogue_entry(self.catalogue_path, row_number=1)
        return replace(entry, count=count) if count is not None else entry

    def test_selects_catalogue_data_rows_after_header(self) -> None:
        entry = self._entry()
        self.assertEqual(entry.row_number, 1)
        self.assertEqual(entry.count, 4)
        self.assertEqual(entry.level, "Error")
        self.assertEqual(entry.component, "Test.Component")

        with self.assertRaises(ValueError):
            load_catalogue_entry(self.catalogue_path, row_number=0)
        with self.assertRaises(LookupError):
            load_catalogue_entry(self.catalogue_path, row_number=100)

    def test_writes_one_trace_per_match_with_file_local_context(self) -> None:
        output_dir = self.root / "trace-output"
        result = write_template_traces(self.log_dir, self._entry(), output_dir=output_dir)

        self.assertEqual(result.catalogue_count, 4)
        self.assertEqual(result.match_count, 4)
        self.assertFalse(result.count_mismatch)
        self.assertEqual(len(result.traces), 4)
        self.assertEqual(
            {trace.output_path.name for trace in result.traces},
            {
                "a-line-2-3.txt",
                "a-line-4-5.txt",
                "a-line-6-7.txt",
                "b-line-2-3.txt",
            },
        )

        first_file_trace = (output_dir / "a-line-2-3.txt").read_text(
            encoding="utf-8"
        )
        second_file_trace = (output_dir / "b-line-2-3.txt").read_text(
            encoding="utf-8"
        )
        self.assertIn("Setup A", first_file_trace)
        self.assertIn("Setup B", second_file_trace)
        self.assertNotIn("Setup A", second_file_trace)
        self.assertIn("Occurrences found in this run: 4", first_file_trace)

    def test_count_mismatch_reports_without_suppressing_traces_and_overwrites(self) -> None:
        output_dir = self.root / "mismatch-output"
        entry = self._entry(count=99)

        first = write_template_traces(self.log_dir, entry, output_dir=output_dir)
        self.assertTrue(first.count_mismatch)
        self.assertEqual(first.match_count, 4)
        self.assertEqual(len(first.traces), 4)

        second = write_template_traces(self.log_dir, entry, output_dir=output_dir)
        self.assertEqual(second.match_count, 4)
        self.assertEqual(len(second.traces), 4)


if __name__ == "__main__":
    unittest.main()
