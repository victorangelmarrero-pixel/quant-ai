# Security
- Secrets only in `.env` (git-ignored). `.env.example` has no values. Never log secrets.
- No funds transfer, no self-modifying limits, no live order without per-order human approval.
- External repos/data are untrusted: audit before use, never execute unaudited scripts, parse XML/PDF defensively.
- Use only official broker interfaces; no private endpoints or browser automation.
- Live-capable modes require an explicit token (`modes.transition`) and cannot be set via environment.
