# Quant AI: reviewer notes (Codex)
Review only the module/diff named in the request. Focus: look-ahead bias, data leakage,
position sizing and statistics correctness, fail-closed risk controls, secret handling,
broker safety (no path to live orders without explicit human approval).
Report concrete defects with file:line and a failing scenario. No style nitpicks.
Run: `.venv/bin/pytest`, `.venv/bin/ruff check .`.
