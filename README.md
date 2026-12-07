# PRISM

Log analysis and diagnostic episode extraction for semiconductor test equipment, with planned random forest classification of expert-defined fault causes.

**Status:** Drain3 template discovery and aggregate reporting are implemented. Five-minute candidate extraction, expert annotation support and the ML pipeline are the next development stages.

## Project context

Equipment-controller logs contain states, commands, responses, errors and multiline messages. PRISM will help domain experts review relevant occurrences together with their preceding context, then evaluate whether known causes can be classified from that evidence.

A template is a recurring message pattern, not a diagnosis. Several occurrences may relate to the same incident. The intern develops the software; domain experts select useful signals, define the taxonomy and label cases.

## Repository approach

Keep parsing and machine learning in **one PRISM repository**, with separate responsibilities and shared versioned data contracts. The current parser is the starting point; ML should be added as a separate package when that phase starts, without duplicating parsing logic.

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
    "C:\PRISM-data\logs\MACHINE-001" `
    --output "C:\PRISM-data\template-summary.csv"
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

## Required next developments

### 1. Preserve discovery artifacts

Save the Drain3 state, configuration and catalogue provenance. Let domain experts select templates using a versioned catalogue. Independent learning runs must not rely on cluster IDs as globally stable identities.

### 2. Extract candidate episodes

For each selected occurrence at time `t`, recover the complete trigger record and preceding messages from the same verified source/session within `[t - 5 minutes, t]`.

Keep ordinary context messages and multiline payloads, not just errors. Preserve source references, flag missing coverage and temporal anomalies, and link overlapping windows without assuming they are separate incidents.

The matching step must use Drain3 with the corresponding saved state, not literal substring searches for template text.

### 3. Support expert review

Produce readable cases and structured episodes. Keep expert annotations separate, recording symptom, cause, evidence, certainty, context sufficiency and incident grouping.

Do not automatically equate logging levels or error keywords with root causes.

### 4. Develop features and random forest

After the annotation pilot, build episode-level features and compare a random forest with a simple baseline.

Keep correlated episodes from the same incident in the same split. Fit learned transformations only on training data, prevent future-information leakage, and report per-class support and errors. Deliver inference using the same saved preprocessing.

Do not promise model accuracy before independently labelled incidents are available.
## Initial candidate episode prototype (synthetic demonstration)

A first, deliberately small episode prototype is available under
`src/parser/log_parser/episodes/`. It reuses the existing `reader.py` and
`assembler.py` modules and does not change the Drain3 pipeline.

The included `data/synthetic_logs/configuration_service.log` is fictional
school-demonstration data. Do not use the proprietary `Logs/` or `trace-log/`
content in a school presentation unless its use has been explicitly approved.

### 1. Install and run episode extraction

From the repository root, using Python 3.12 or newer:

```powershell
python -m pip install -e .
prism-episodes data/synthetic_logs/configuration_service.log --output-dir data/episodes
```

Alternatively, without installing the console command:

```powershell
python -m src.parser.log_parser.episodes.episode_extractor data/synthetic_logs/configuration_service.log --output-dir data/episodes
```

The prototype creates:

- `data/episodes/candidate_episodes.csv` — spreadsheet-friendly episode summary.
- `data/episodes/candidate_episodes.json` — structured episode records, including message lists.

### 2. Run the clustering experiment

```powershell
python scripts/experiment_episode_clustering.py
```

This creates `data/episodes/episode_clusters.csv` and prints pairwise cosine
similarities. Adjust the similarity threshold with `--threshold`, for example
`--threshold 0.25`.

### 3. Run the test

```powershell
python -m unittest discover -s tests -p "test_episode_extractor.py" -v
```

### Prototype assumptions and limitations

- Only records recognised by the current tab-separated `header_parser.py`
  format are considered; malformed/unrecognised lines are currently skipped by
  this episode prototype.
- Error, Critical and Fatal levels are provisional trigger levels.
- Triggers are grouped when operational state matches and the time between
  consecutive triggers is at most 120 seconds (configurable with
  `--max-trigger-gap`).
- A message containing a recovery keyword closes the active candidate episode.
- Non-trigger messages between triggers are retained as related evidence.
- This first version starts an episode at its first trigger; it does not yet
  retrieve preceding context or infer a confirmed incident boundary.
- The clustering script uses TF-IDF and cosine similarity with a transparent
  connected-component threshold grouping. It has no external ML dependency.
  Similarity groups are not root-cause labels.
- Root causes remain `UNCONFIRMED`; expert review is required before labelling.

These rules are demonstration defaults for discussion, not validated domain
rules. Review them with domain experts before applying them to approved
operational logs.
