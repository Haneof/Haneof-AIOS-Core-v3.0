# AIOS Core v3.0

**A device-resident AI companion core: durable memory, a multidimensional
world model, and a reliability-first runtime — built in the open.**

AIOS is an experimental operating layer for a long-lived personal AI
companion that lives on the user's own device rather than in a chat window.
Instead of treating each conversation as disposable, AIOS keeps a durable,
structured model of the user's world — people, relationships, goals,
events, and the AI's own evolving self-model — and reasons over that model
continuously, including between conversations.

This repository contains the v3.0 core: the world kernel, memory and
continuity systems, cognition pipeline, and the test harnesses used to
validate them. It is under active development (see
[Current status](#current-status-december-2026)) and is not yet a
consumer product — there is intentionally no interaction UI yet. The
current phase is about making the base reliable before building on top
of it.

> 中文简介：AIOS 是一个常驻在用户设备上的 AI 陪伴系统核心。它不把每次对话当作一次性的，而是维护一个持久、结构化的“世界模型”——人物、关系、目标、事件，以及 AI 自身的自我模型——并在对话之间持续推理。本仓库是 v3.0 核心：世界内核、记忆与连续性系统、认知管线及其测试体系。目前处于积极开发阶段，先把基础可靠性做扎实，暂无交互界面。

## Why AIOS

Most AI assistants forget. Context windows fill up, sessions end, and the
relationship resets. AIOS explores the opposite design:

- **Durable memory, not chat history.** Facts, events, and relationships
  are stored as structured, revisable records with evidence and revision
  history — not as an ever-growing transcript.
- **A world model, not a prompt.** The core maintains a multidimensional
  graph of entities and dimensions (identity, relationships, goals,
  cognition, narrative, …) that projections and queries run against.
- **Continuity between conversations.** Background runtime, wake cycles,
  periodic review, and summary chains let the system consolidate memory
  and notice what changed while the user was away.
- **Reliability before features.** Every subsystem is specified in a
  written constitution, implemented behind contracts, and covered by
  tests — including long-horizon "virtual life" / habitation simulations
  that run the core for extended periods to surface drift and decay.

## Core modules

The Python package lives in `src/aios_core/` (Python ≥ 3.12):

| Area | Modules | What it does |
| --- | --- | --- |
| World kernel | `world_graph`, `dimensions`, `ai_world`, `projections` | The multidimensional entity/dimension graph everything else reads and writes |
| Memory & continuity | `context`, `summaries`, `storage`, `revision`, `writeback` | Long-context continuity, summary chains, persistence, evidence-based revision of stored facts |
| Cognition | `cognition`, `curves`, `narrative`, `recommendation` | Cognitive derivation, personality/relationship curves, narrative tracking, memory recommendation |
| Ingest & cleaning | `ingest`, `cleaning`, `events` | Taking in conversations and external data, cleaning and structuring them into events |
| Runtime | `runtime`, `wake`, `execution`, `headless`, `dependency` | Background runtime, wake/sleep cycles, task execution, headless CLI |
| Interaction plumbing | `communication`, `query`, `prompts`, `tools`, `policy`, `contracts` | Query interface, prompt assembly, tool surface, policy and contract enforcement |
| Review | `review` | Periodic review and growth loops over stored memory |

Supporting material around the code:

- `docs/constitution/` — the design constitutions each subsystem is built
  against (world model, memory, cognition, identity continuity, …)
- `docs/architecture/` — architecture notes, capability audits, and the
  development master plan
- `docs/testing/` — habitation harness and recall benchmark notes
- `governance/` — decision records, acceptance receipts, and the task board
- `experiments/` — A/B experiments (cleaning, prompt separation, summary
  verification)
- `tools/` — check scripts, benchmarks, and agent-gateway tooling
- `PROJECT_MASTER_MAP.md` — map of the whole project
- `AIOS_v3.0_CURRENT_CHECKPOINT.md` — the running development checkpoint

## Current status (December 2026)

- **Version:** `0.3.0.dev0`, fused working baseline of the v3.0 core
- **Focus right now:** base reliability, memory/continuity correctness,
  virtual-life (habitation) testing, and bug fixing — before any
  interaction UI is built
- **Recent work:** FastEmbed integration and its offline guards, CI
  hardening, remote-agent gateway (issue/PR inbox with regression audit),
  capability audit (`docs/architecture/AIOS_V3_CURRENT_CAPABILITY_AUDIT_2026-12-02.md`)
- **Tests:** a large pytest suite under `tests/` (unit, integration,
  cognition, context, habitation, persistence, runtime, audit, …), run in CI

This is a research-grade, single-maintainer project developed in the
open. Expect churn: APIs and internal structures change as the design
converges, and the governance/checkpoint documents are the source of
truth for where things stand.

## Getting started

Requires Python ≥ 3.12.

```bash
git clone https://github.com/Haneof/Haneof-AIOS-Core-v3.0.git
cd Haneof-AIOS-Core-v3.0

# Install the core (runtime deps: pydantic, tzdata)
pip install -e .

# Headless entry point
aios-core-headless --help
```

### Running the tests

```bash
pip install -e ".[dev]"   # adds pytest and jsonschema
pytest
```

Pytest is preconfigured in `pyproject.toml` (`pythonpath = ["src"]`,
`testpaths = ["tests"]`). Tests marked `live` require a real provider
endpoint and `AIOS_LIVE_PROVIDER=1`; everything else runs offline.

## Roadmap

1. **Base reliability** — persistence, continuity, and summary chains that
   never silently lose memory (in progress)
2. **Virtual-life validation** — longer habitation runs and recall
   benchmarks to measure memory quality over time (in progress)
3. **Cognition hardening** — derivation quality, curve calibration,
   narrative consistency
4. **Interaction layer** — only after the base is trustworthy: device
   embedding (see `docs/architecture/AIOS_Android_Embedding_Architecture_Phase1.md`)
   and a user-facing interface

## Contributing

Issues and discussion are welcome. Because the design is
constitution-driven, substantive changes should reference the relevant
document in `docs/constitution/` and come with tests. Please run the full
offline suite (`pytest`) before opening a pull request.

## License

Apache License 2.0 — see [LICENSE](LICENSE).
