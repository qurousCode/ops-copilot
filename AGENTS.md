# AGENTS.md — Ops Copilot Agent Execution Contract

This file is read by coding agents working on this repository.
Treat `OPS_COPILOT_IMPLEMENTATION.md` and `OPS_COPILOT_API_SPEC.md` as the
authoritative engineering contract.

## Phases

| Phase | Scope |
|-------|-------|
| 1 | Scaffold, Docker, config, DB connection, migrations, health endpoint |
| 2 | Domain models, state machine, capacity rules, audit service, routing, seed data |
| 3 | REST API endpoints per API_SPEC |
| 4 | OCR + LLM provider interfaces, real and mock providers, failure handling |
| 5 | Disruption handling, proposal lifecycle, atomic approval |
| 6 | React dashboard, map, SSE, proposal UI, OCR UI, audit timeline |
| 7 | Unit, integration, failure, and end-to-end tests |
| 8 | Polish, README, demo controls, Docker reliability |
| 9 | Release audit |

## Invariants

- Never delete an order.
- Never allow rider capacity to go negative.
- LLM output is untrusted; validate with Pydantic and business rules before use.
- Only the `/proposals/{id}/approve` endpoint may commit a proposal to live state.
- Every AI failure must be recorded; never silently swallow and continue.
- Approval is transactional; partial reassignment is never allowed.

## Working rules

- Do not redesign the architecture mid-phase without a failing-test reason.
- Do not add infrastructure (Redis, Kafka, etc.) without necessity.
- Business logic lives in `backend/app/services/`, not in route handlers or React components.
- After each phase: run tests, report results honestly, do not claim success without evidence.
