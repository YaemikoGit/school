# PRISM

Log analysis and diagnostic episode extraction for semiconductor test equipment, with planned random forest classification of expert-defined fault causes.

**Status:** Drain3 template discovery and aggregate reporting are implemented. Five-minute candidate extraction, expert annotation support and the ML pipeline are the next development stages.

## Project context

Equipment-controller logs contain states, commands, responses, errors and multiline messages. This project will help domain experts review relevant occurrences together with their preceding context, then evaluate whether known causes can be classified from that evidence.

A template is a recurring message pattern, not a diagnosis. Several occurrences may relate to the same incident. The intern develops the software; domain experts select useful signals, define the taxonomy and label cases.

## Repository approach

Keep parsing and machine learning in **one project repository**, with separate responsibilities and shared versioned data contracts. The current parser is the starting point; ML should be added as a separate package when that phase starts, without duplicating parsing logic.

This README describes the intended repository. Planned modules are not necessarily implemented.

## What is already implemented

The entry point is [src/parser/drain3_log_templates.py](src/parser/drain3_log_templates.py), backed by [src/parser/log_parser/](src/parser/log_parser/):

| Module | Responsibility |
|---|---|
| [reader.py](src/parser/log_parser/reader.py) | Stream lines with paths and line numbers |
| [header_parser.py](src/parser/log_parser/header_parser.py) | Recognize timestamp, thread, state, level, component and body |
| [assembler.py](src/parser/log_parser/assembler.py) | Assemble multiline records |
| [drain3_pipeline.py](src/parser/log_parser/drain3_pipeline.py) | Learn templates and match records in a second pass |
| [csv_writer.py](src/parser/log_parser/csv_writer.py) | Aggregate template counts |
| [main.py](src/parser/log_parser/main.py) | Orchestrate the CLI |

The result is a CSV with:

```text
count, state, level, component, cluster_id, match_status, template
```

Records are grouped by level, component, template, match status and state, prioritizing severe levels. The `template` contains only the Drain3 message-body template; `cluster_id` may therefore repeat across different states. The CSV does **not** export diagnostic episodes or one row per original message.

### Verification

- The repository includes `tests/test_trace_batch.py`; the synthetic episode prototype adds `tests/test_episode_extractor.py`. Run the relevant test modules with `python -m unittest discover -s tests -v`.

## Running the current catalogue pipeline

Use an approved Python 3.12+ environment. The project and its Drain3 dependency are declared in `pyproject.toml`; there is no lockfile. Install the project from the repository root, then use its CLI:

From the repository root, with Python available:

```powershell
python -m pip install .
prism-catalogue --help

prism-catalogue `
    "C:\data\logs\MACHINE-001" `
    --output "C:\data\template-summary.csv"
```

Replace these example paths with authorized input/output locations. The output parent directory must exist.
Do not copy the original virtual environment into Git.

**Current caveats:**

- Supply both paths explicitly: the wrapper's defaults point to paths under `src/parser/` and are not portable to other checkouts.
- Only `.log` files directly inside the input directory are processed.
- Files are ordered by name; session continuity is not validated.
- Output CSV can overwrite an existing file; choose a new output path.
- Drain3 state is temporary and removed after the run.
- Decoding loss and some malformed-input cases require improved reporting for episode extraction.