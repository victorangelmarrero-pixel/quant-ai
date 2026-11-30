# OpenJarvis evaluation (2026-11-30)

Inspection was read-only: directory listing of `~/OpenJarvis` (upstream checkout at commit 67cb1bd) and `~/.openjarvis` file names, and `config.toml` engine lines. No personal config, memory, database or secrets were read or modified, and nothing was started or stopped.

## Observed
- Python framework (>= 3.11) with agents, scheduler, memory, connectors (e.g. RSS news), MCP, A2A, daemon, telemetry and "channels" modules. Default engine is Ollama at localhost with `qwen3.5:2b`.
- A user instance exists with agent, approval, audit, digest, knowledge and memory SQLite databases and a server lock/pid file, i.e. a general personal-assistant installation with its own state.

## Assessment for Quant AI
- Benefits: ready-made news RSS connector, scheduling and memory, digest generation.
- Costs/risks: second scheduler and second memory store competing with the deterministic worker and launchd; broader tool/agent surface (MCP, channels, A2A, sandbox) that conflicts with the rule that AI has no unrestricted access to the trading system; extra RAM beside Ollama on a 16 GB machine; shared personal data in `~/.openjarvis`.
- Decision: **not adopted**. Quant AI uses a direct, minimal Ollama client (`src/quant_ai/intel/`) with schema-validated outputs, a hash-chained provenance log, memory gating and a deterministic fallback. OpenJarvis is not a dependency, is not given any path to trading state, and no cloud fallback is enabled anywhere. Revisit only for a separate, sandboxed news-gathering role whose output is written as untrusted timestamped text files.
