# Ops Copilot for Disrupted Deliveries — Implementation Specification

## 0. Purpose

This document is the implementation contract for the supplied problem statement. Treat the problem statement as the product requirement source and this document as the engineering execution plan.

The goal is a small, polished, reliable web application that demonstrates:

1. multi-source order intake and capacity-aware routing;
2. live rider/order visibility on a map;
3. address image → OCR → structured-address AI pipeline;
4. rider-disruption → AI reassignment proposal → dispatcher approval workflow;
5. auditability;
6. resilience when OCR/LLM services fail;
7. reproducible Docker-based execution.

Do not build a large logistics platform. Build the smallest system that convincingly satisfies the entire rubric.

---

## 1. Non-Negotiable Product Invariants

These rules are more important than any UI feature or AI-generated reasoning.

### 1.1 Order integrity
- An order must never disappear because of reassignment, failure, rejection, restart, or AI failure.
- Every order must always have a valid visible status.
- Supported statuses:
  - `UNASSIGNED`
  - `ASSIGNED`
  - `IN_TRANSIT`
  - `DELIVERED`
  - `FAILED`
  - `UNPLACED`
- Reassignment changes ownership; it never deletes/recreates the order as a substitute for state transition.

### 1.2 Capacity integrity
- Rider bag capacity is enforced by backend code, never by the frontend or LLM.
- An order cannot be assigned if the rider's remaining capacity is insufficient.
- Every reassignment must recalculate the affected riders' loads.
- Concurrent approval/assignment attempts must be protected by transactional validation.

### 1.3 Human approval boundary
- LLM output is untrusted input.
- LLM proposals must be stored separately from live operational state.
- Generating or editing a proposal must NOT modify order assignment, rider load, or order status.
- Only an explicit dispatcher approval endpoint may commit a proposal.
- Approval must re-read current state and revalidate every proposed change before committing.
- If any validation fails, the entire transaction must fail; no partial reassignment is allowed.

### 1.4 AI failure integrity
- OCR failure must not modify unrelated order fields.
- LLM timeout/error/malformed JSON must not modify operational state.
- Original uploaded images must remain preserved.
- Retry and manual-entry paths must remain available.
- Low-confidence address extraction must produce `UNPLACED`, not a guessed location.

### 1.5 Auditability
The system must record at minimum:
- OCR extracted text;
- OCR/processing status;
- AI proposal creation and contents;
- dispatcher edits;
- dispatcher approval/rejection;
- relevant state changes;
- timestamp for every event.

### 1.6 Source/location integrity
- Each order has a pickup location and a delivery address.
- Multiple pickup locations must be supported.
- LLMs must not invent coordinates.
- A delivery marker is created only when a valid location has been resolved through trusted input or a configured geocoder.

---

## 2. Recommended Stack

Use the suggested stack because it minimizes implementation risk and matches the evaluation language.

### Frontend
- React
- TypeScript
- Vite
- Tailwind CSS
- React-Leaflet

### Backend
- Python
- FastAPI
- Pydantic
- SQLAlchemy
- Alembic

### Database
- PostgreSQL

### Realtime
- Server-Sent Events (SSE)

### AI
- Hugging Face Transformers
- `microsoft/trocr-base-printed` as default OCR model
- Provider-agnostic LLM interface; implement the provider available through environment variables
- Pydantic validation for structured LLM responses

### Infrastructure
- Docker
- Docker Compose

Avoid Redis, Kafka, Celery, Kubernetes, vector databases, microservices, or other infrastructure unless implementation necessity is proven. The project is a time-constrained hackathon application.

---

## 3. System Architecture

```text
React + Tailwind + React-Leaflet
            |
         REST/SSE
            |
        FastAPI API
            |
   +--------+---------+----------------+
   |        |         |                |
 Orders   Routing    AI services      Realtime
   |        |         |                |
   +--------+---------+----------------+
            |
        PostgreSQL
```

AI services:

```text
Address image
    |
    v
TrOCR
    |
    v
Raw OCR text
    |
    v
LLM structured extraction
    |
    v
Pydantic validation
    |
    v
Geocoder / manual confirmation
    |
    +----> PLACED
    |
    +----> UNPLACED
```

Disruption workflow:

```text
Rider disruption
       |
       v
Identify remaining eligible orders
       |
       v
Deterministic candidate analysis
       |
       v
LLM proposal generation
       |
       v
Pydantic validation + rule validation
       |
       v
PENDING proposal
       |
       v
Dispatcher reviews / edits / rejects / approves
       |
       v
Transactional approval
       |
       v
Realtime update + audit event
```

---

## 4. Recommended Repository Structure

```text
ops-copilot/
├── backend/
│   ├── app/
│   │   ├── api/
│   │   ├── core/
│   │   ├── db/
│   │   ├── models/
│   │   ├── schemas/
│   │   ├── services/
│   │   │   ├── routing.py
│   │   │   ├── ocr.py
│   │   │   ├── llm.py
│   │   │   ├── disruption.py
│   │   │   ├── proposals.py
│   │   │   ├── audit.py
│   │   │   ├── geocoding.py
│   │   │   └── realtime.py
│   │   └── main.py
│   ├── tests/
│   ├── alembic/
│   └── Dockerfile
├── frontend/
│   ├── src/
│   │   ├── api/
│   │   ├── components/
│   │   ├── hooks/
│   │   ├── pages/
│   │   ├── types/
│   │   └── App.tsx
│   └── Dockerfile
├── data/
│   └── demo/
├── docs/
├── docker-compose.yml
├── .env.example
├── AGENTS.md
└── README.md
```

Keep business logic in services, not route handlers and not React components.

---

## 5. Domain Model

### Rider
Fields:
- `id`
- `name`
- `capacity_g`
- `current_load_g`
- `status` (`AVAILABLE`, `BUSY`, `BROKEN`, `OFFLINE`)
- `lat`
- `lng`
- timestamps

### PickupLocation
Fields:
- `id`
- `name`
- `lat`
- `lng`
- `address`

### Order
Fields:
- `id`
- `pickup_location_id`
- `raw_address`
- `structured_address` JSON
- `latitude` nullable
- `longitude` nullable
- `weight_g`
- `priority` (`LOW`, `NORMAL`, `HIGH`)
- `status`
- `assigned_rider_id` nullable
- `source_image_path` nullable
- `ocr_text` nullable
- `ocr_confidence` nullable
- `ocr_status`
- timestamps

### Proposal
Fields:
- `id`
- `type` (`REASSIGNMENT`)
- `status` (`PENDING`, `APPROVED`, `REJECTED`, `INVALID`, `EXPIRED`)
- `source_rider_id`
- `affected_orders` JSON
- `proposed_changes` JSON
- `reasoning`
- `warnings` JSON
- `confidence` nullable
- `created_at`
- `reviewed_at`
- `reviewed_by` nullable

### AuditLog
Fields:
- `id`
- `entity_type`
- `entity_id`
- `action`
- `actor_type` (`SYSTEM`, `AI`, `DISPATCHER`)
- `details` JSON
- `created_at`

### Disruption
Fields:
- `id`
- `rider_id`
- `type`
- `status`
- `created_at`
- `resolved_at` nullable

---

## 6. Order State Machine

Supported states:

```text
UNPLACED -> UNASSIGNED -> ASSIGNED -> IN_TRANSIT -> DELIVERED
                                  \-> FAILED
UNASSIGNED -----------------------> ASSIGNED
ASSIGNED -------------------------> FAILED
IN_TRANSIT -----------------------> FAILED
```

Rules:
- `UNPLACED` means the system does not have sufficient trustworthy location data for placement.
- An `UNPLACED` order may be manually corrected; it must not be auto-guessed.
- `UNASSIGNED` is a valid operational state, not an error.
- The UI must display all states.
- An order cannot be removed from the database to satisfy a workflow.

---

## 7. Routing Strategy

Use deterministic heuristic routing. The LLM is not the routing engine.

### Step A — Candidate filtering
For an order, a rider is eligible only if:
- rider is operational;
- order is placeable;
- rider capacity after assignment would remain >= 0;
- no business rule forbids the assignment.

### Step B — Candidate scoring
Use a simple documented score such as:

```text
score =
    pickup_distance_km * 1.0
  + delivery_distance_km * 1.0
  + capacity_utilization_after_assignment * 0.5
  - priority_bonus
```

The exact coefficients are implementation parameters. Keep them configurable and document them in README.

Suggested priority bonuses:
- HIGH: 3
- NORMAL: 1
- LOW: 0

The selected candidate is the minimum valid score.

### Step C — No feasible rider
If no candidate satisfies capacity/business rules:
- keep the order `UNASSIGNED`;
- visibly show it in the UI;
- do not silently discard it.

### Important
Distance should use a deterministic geographic calculation such as Haversine distance. Do not call an LLM to calculate distance.

---

## 8. Initial Rider Positions

Use a fixed set of demo coordinates and document the rationale in the README: riders begin near the cluster of pickup locations rather than at one central depot.

Use seed data only for the demo. Do not invent real-world business relationships.

Rider positions should update when their simulated state changes. A full real GPS simulator is unnecessary.

---

## 9. Address OCR Pipeline

### Required sequence

```text
upload image
-> persist image
-> OCR
-> raw text
-> confidence/status
-> LLM address structuring
-> Pydantic validation
-> geocoding/resolution
-> PLACED or UNPLACED
```

### OCR
Default implementation:
- Hugging Face Transformers
- `microsoft/trocr-base-printed`

Wrap OCR behind an interface such as:

```python
class OCRProvider(Protocol):
    def extract(self, image_path: str) -> OCRResult: ...
```

### Failure behavior
On OCR failure:
- preserve image;
- store error status;
- expose retry;
- expose manual entry;
- do not mutate unrelated order fields.

### Confidence
If confidence is below a configured threshold, do not create map coordinates from guesswork. Mark the order `UNPLACED` and show the raw OCR text for dispatcher correction.

### LLM structuring
LLM input should include the raw OCR text and a strict schema description.
The LLM must return structured JSON only.
Validate with Pydantic.
Malformed output = processing failure, not a partial update.

### Coordinates
The LLM never returns authoritative coordinates. Coordinates come from the configured geocoder or trusted/manual data.

---

## 10. LLM Provider Design

Create a provider interface:

```python
class LLMProvider(Protocol):
    def structure_address(self, raw_text: str) -> StructuredAddress: ...
    def propose_reassignment(self, context: ReassignmentContext) -> ReassignmentProposal: ...
```

Environment selection:

```env
LLM_PROVIDER=gemini
```

At minimum provide:
- configured real provider;
- deterministic mock provider for tests/demo fallback.

The mock provider must be explicit and controlled by configuration, for example:

```env
DEMO_MODE=true
```

Do not silently pretend that mock output is real model output.

---

## 11. Disruption Handling

When a rider breaks down:

1. Mark rider `BROKEN`.
2. Identify the rider's remaining eligible orders.
3. Do NOT automatically reassign them.
4. Calculate feasible destination riders using deterministic backend logic.
5. Send current state and candidate information to the LLM.
6. Validate returned JSON with Pydantic.
7. Validate proposed changes against deterministic constraints.
8. Store a `PENDING` proposal.
9. Emit a realtime event.
10. Dispatcher reviews proposal.
11. Dispatcher may edit proposed rider choices.
12. Dispatcher approves or rejects.
13. Approval revalidates everything against current database state.
14. Apply all changes in one DB transaction.
15. Write audit events.
16. Emit realtime events.

### Proposal cannot directly change operational data
The proposal is a suggestion object until approval.

---

## 12. Proposal Validation Rules

Before approval, validate:

- proposal exists;
- proposal status is `PENDING`;
- source rider is currently disrupted or otherwise invalid for remaining work;
- every referenced order exists;
- every referenced order still belongs to the expected source rider or current proposal condition is otherwise explicitly supported;
- target rider exists and is operational;
- target rider has enough remaining capacity;
- order has not already been delivered or failed;
- no target assignment would exceed capacity;
- no order appears twice in conflicting assignments.

If any validation fails:
- reject the transaction;
- leave live state unchanged;
- record an audit/event describing the failure.

---

## 13. Transactional Approval

Approval must conceptually execute:

```text
BEGIN

lock/reload affected riders and orders
validate proposal
validate capacities
validate order states
apply all assignment changes
recalculate affected rider loads
write audit logs
mark proposal APPROVED

COMMIT
```

Any exception:

```text
ROLLBACK
```

Never implement approval as a sequence of unrelated API calls from the frontend.

---

## 14. Realtime Updates

Use SSE because it is simpler than WebSockets for one-way server-to-dashboard state updates.

Emit events for:
- rider updated;
- order updated;
- order assignment changed;
- disruption created;
- proposal created;
- proposal updated;
- proposal approved/rejected;
- OCR status changed;
- audit event created.

Frontend should optimistically avoid changing final business state. The authoritative state comes from the backend event/API response.

---

## 15. Resilience Strategy

Every external/slow AI operation must have:
- timeout;
- exception boundary;
- explicit persisted processing state;
- retry path;
- manual fallback where appropriate.

Never do this:

```python
try:
    ai_result = call_ai()
except Exception:
    ai_result = None
apply_state_change(ai_result)
```

Instead:

```text
external call
    |
    +-- success -> validate -> continue
    |
    +-- failure -> record failure -> preserve current state -> retry/manual path
```

LLM output is never trusted merely because the API returned HTTP 200.

---

## 16. Demo Mode

Create a deterministic demo reset endpoint/script.

Demo dataset should contain:
- 4 riders;
- 3 pickup sources;
- 20–30 orders;
- varied weights;
- LOW/NORMAL/HIGH priorities;
- a few initially unassigned orders;
- at least one image-based order;
- enough remaining capacity to demonstrate useful reassignments.

Required demo controls:
- Reset demo
- Simulate rider breakdown
- Simulate OCR failure
- Simulate LLM failure

These controls exist to prove resilience and reproducibility.

---

## 17. UI Requirements

Primary dashboard areas:

1. live map;
2. rider cards;
3. order table/list;
4. unassigned/unplaced queue;
5. AI proposal panel;
6. OCR workflow panel/modal;
7. audit timeline;
8. system health indicators.

Map markers should visually distinguish:
- riders;
- pickup locations;
- assigned active orders;
- unassigned orders;
- failed orders.

Proposal UI must make the approval boundary visually obvious:

```text
AI PROPOSAL — NOT YET APPLIED

O101 -> Rider B
O103 -> Rider C

[Edit]
[Reject]
[Approve]
```

After approval, show a clear confirmation and updated map/state.

---

## 18. Testing Strategy

### Unit tests
Test:
- routing score;
- Haversine distance;
- capacity calculations;
- state transitions;
- proposal validation;
- OCR parsing;
- LLM schema validation.

### Integration tests
Test:
- order assignment;
- OCR lifecycle;
- disruption lifecycle;
- proposal creation;
- proposal edit;
- approval transaction;
- SSE event creation.

### Failure tests
Explicitly test:
- OCR timeout;
- OCR malformed result;
- LLM timeout;
- LLM malformed JSON;
- stale proposal;
- insufficient target capacity;
- duplicate assignment;
- database rollback during approval.

### End-to-end scenario
Must pass:

```text
seed
-> order visible
-> assign
-> upload address image
-> OCR
-> structured address
-> map marker
-> rider breakdown
-> proposal
-> dispatcher edit
-> approval
-> order/rider state update
-> audit trail
```

---

## 19. Docker Requirements

`docker compose up --build` should start:
- frontend;
- backend;
- PostgreSQL.

Backend startup should:
- wait for DB readiness;
- run migrations or provide a deterministic migration command;
- expose health endpoint.

Provide `.env.example` with every configurable value.
Never commit secrets.

---

## 20. Agent Execution Protocol

The coding agent must work in phases and must NOT repeatedly redesign the architecture.

### Phase 1 — Scaffold
Create repository structure, Docker files, configuration, DB connection, migrations, health endpoint.

### Phase 2 — Domain core
Implement models, state machine, capacity rules, audit service, deterministic routing.

### Phase 3 — API
Implement endpoints exactly as defined in `API_SPEC.md`.

### Phase 4 — OCR/LLM
Implement provider interfaces, real providers where configured, deterministic demo/mock providers, validation and failure states.

### Phase 5 — Disruption
Implement proposal lifecycle and atomic approval.

### Phase 6 — Realtime/UI
Build map dashboard, SSE integration, OCR UX, proposal UX, audit timeline.

### Phase 7 — Tests
Add all invariant and failure tests.

### Phase 8 — Polish
Fix visual quality, README, demo controls, Docker reliability.

### Phase 9 — Release audit
Run full tests, build, Docker Compose, seed/reset demo, and verify every rubric requirement.

At the end of every phase:
- run relevant tests;
- report files changed;
- report commands executed;
- report failures honestly;
- do not claim a feature works without executing it.

---

## 21. What NOT to Build

Unless required to fix a concrete failure, do not add:
- authentication/roles;
- payments;
- route-optimization solvers;
- microservices;
- event brokers;
- Kubernetes;
- vector search;
- RAG;
- complex analytics;
- native mobile apps.

The objective is a highly reliable, demonstrable core.

---

## 22. Final Acceptance Criteria

The project is ready only when all of the following are true:

- `docker compose up --build` works on a clean environment.
- The dashboard loads.
- Multiple pickup locations are represented.
- Riders and orders are visible on the map.
- Unassigned orders are visible.
- Capacity limits are enforced server-side.
- OCR uses the specified Hugging Face model or configured equivalent.
- OCR failures do not crash the app.
- LLM failures do not crash the app.
- Low-confidence/unresolved addresses remain `UNPLACED`.
- Original address image is preserved.
- Rider disruption can be simulated.
- LLM proposal is stored as `PENDING`.
- Proposal generation does not modify operational state.
- Dispatcher can edit/reject/approve.
- Approval revalidates current state and capacity.
- Approval is atomic.
- Audit log contains all important events.
- Realtime dashboard reflects committed state.
- Demo reset reproduces the same scenario.
- README documents setup, design choices, architecture, limitations, and future work.

This specification should be treated as the stable engineering contract. Do not redesign core behavior after implementation has begun unless a failing test or explicit requirement demands it.
