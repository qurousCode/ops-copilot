# Ops Copilot for Disrupted Deliveries

Ops Copilot is a dispatcher dashboard for monitoring delivery orders and rider capacity, reviewing address OCR, and handling rider disruptions through an explicit proposal and approval workflow. Reassignment suggestions remain pending until a dispatcher approves them.

## Features

- Live map with delivery, pickup, rider, disrupted rider, and failed order markers.
- Rider capacity cards and searchable status filters for the order list.
- Paginated, server-filtered order management with rider/source/date/weight filters, allow-listed sorting, detail history, and safe edits.
- Assigned-order weight edits validate and adjust the linked rider load atomically; assignment changes remain in the disruption proposal approval flow.
- Address image upload, OCR status and text review, retry, and confirmed manual address entry.
- Dispatcher order intake with configured pickup selection, deterministic rider preview, eligible rider override, and idempotent transactional creation.
- Rider delivery completion with confirmation, immediate active-list removal, retained delivery history, and capacity release.
- Rider breakdown simulation and AI assisted reassignment proposals with edit, reject, and approve actions.
- Server sent event (SSE) updates, health indicators, and a recent audit timeline.
- Deterministic demo reset containing 4 riders, 3 pickup locations, and 24 orders.

## Architecture and stack

```text
React + TypeScript + Vite + React-Leaflet
              | REST / SSE
FastAPI + Pydantic + SQLAlchemy + Alembic
              |             | OCR / LLM / geocoder providers
          PostgreSQL 16
```

The backend owns routing, capacity validation, proposal validation, and transactional approval. AI output is treated as untrusted input. Proposal generation and editing do not update live assignments; only the proposal approval endpoint can apply them.

## Repository layout

```text
backend/app/api/       REST endpoints
backend/app/services/  routing, proposal, OCR, geocoding, audit, events
backend/app/db/        database setup and deterministic seed data
backend/alembic/       database migrations
backend/tests/         unit, integration, resilience, and end-to-end tests
frontend/src/          dispatcher dashboard and map
docker-compose.yml     local three-service stack
.env.example           documented configuration template
```

## Prerequisites

- Docker Desktop with Docker Compose v2
- For frontend development outside Docker: Node.js and npm (see `frontend/package.json`)
- For backend development outside Docker: Python matching `backend/pyproject.toml`

## Configure and run

```powershell
Copy-Item .env.example .env
docker compose up --build -d
docker compose ps
```

The backend waits for PostgreSQL, applies Alembic migrations at startup, and loads deterministic seed data into an empty database. No manual database setup is needed.

| Service | Address |
|---|---|
| Dashboard | http://localhost:3000 |
| API | http://localhost:8000 |
| API documentation | http://localhost:8000/docs |
| Health | http://localhost:8000/health |

Stop while retaining database and uploaded images with `docker compose down`. To remove the local demo database and image volume as well, use `docker compose down -v`.

## Environment and providers

Copy `.env.example` and change only the values you need. Compose maps `APP_DEBUG=false` to the backend `DEBUG` setting by default. Never put a real key in source control.

### Demo mode

The defaults use `DEMO_MODE=true`, `LLM_PROVIDER=mock`, `OCR_PROVIDER=trocr`, `OCR_MODEL=microsoft/trocr-base-handwritten`, and `GEOCODER_PROVIDER=nominatim`. Address structuring uses the deterministic mock provider unless explicitly configured. Nominatim performs live geocoding and requires network access. The optional mock providers return synthetic fixture results and record their provider identity in audit data; they are not represented as real external model results. Demo failure controls arm the next eligible OCR or LLM operation to produce a recorded failure.

### Real providers

- **OCR:** TrOCR is the Docker demo default. `OCR_MODEL` selects either `microsoft/trocr-base-handwritten` or `microsoft/trocr-base-printed`; the models target different text styles and neither is claimed to recognize both reliably. The handwriting model receives conservative grayscale contrast normalization and ink-bounds cropping; the original uploaded image is preserved. The image installs CPU PyTorch and Transformers (`INSTALL_TROCR=true`); first inference downloads model weights and may require network access, disk space, memory, and additional startup time. `OCR_TIMEOUT_SECONDS` bounds the OCR operation and `OCR_CONFIDENCE_THRESHOLD` controls low confidence handling. Reported confidence is a heuristic average of generated-token probabilities, not calibrated recognition accuracy. On the supplied handwritten sample, TrOCR improved with the handwriting model and crop preprocessing but still made place-name errors, so reliable address resolution is not claimed.
- **LLM:** Set `LLM_PROVIDER=gemini`, set `GEMINI_API_KEY` in the untracked local `.env`, and configure `LLM_TIMEOUT_SECONDS`. This repository supports Gemini and mock providers; live Gemini behavior has not been externally verified here.
- **Geocoder:** Nominatim is the Docker default and requires network access; unresolved addresses remain `UNPLACED`. `GEOCODER_PROVIDER=mock` opts into deterministic synthetic fixtures for tests, and `GEOCODER_TIMEOUT_SECONDS` controls the live request timeout.
- `MAX_UPLOAD_BYTES` limits uploaded address image size. `VITE_API_BASE_URL` optionally sets the separate API origin embedded in the frontend build. It is blank for local Vite/Docker runs, which proxy `/api` to FastAPI.

`docker-compose.yml`, `backend/app/core/config.py`, and `.env.example` define defaults and supported settings. `OCR_PROVIDER` supports `mock|trocr`; `OCR_MODEL` selects the printed or handwriting TrOCR model; `LLM_PROVIDER` supports `mock|gemini`; `GEOCODER_PROVIDER` supports `mock|nominatim`. Set `APP_DEBUG=true` to enable backend debug mode through Compose. Pytest sets deterministic mock providers in its own process; release/demo Compose defaults select real TrOCR and Nominatim and do not fall back to mocks if runtime dependencies are missing.

## Dispatcher demo workflow

1. Sign in with an administrator-created account. Dispatcher accounts open the operations dashboard; rider accounts open only their own rider dashboard.
2. Check backend, database, OCR, LLM, and SSE status in the dispatcher overview.
3. Choose **Reset workspace** to restore 4 riders, 3 pickups, and 24 fixed orders. Existing operational demo changes are discarded; linked demo rider login accounts stay linked to the same seeded rider.
4. Select an order in the OCR workbench. Upload an address label image, review its preserved image, OCR status, extracted text, confidence, structured address, and resulting coordinates. Retry OCR after an error, or enter a confirmed address and coordinates manually. Unresolved addresses remain `UNPLACED`; the UI does not guess coordinates.
5. Choose **+ New Order**, select one of the configured pickup sources, and enter the customer, address, weight, priority, and verified coordinates if available. Review the live rider score and optionally select another eligible rider. The API atomically creates and assigns the order when the location is verified; without verified coordinates it remains `UNPLACED` for address review.
6. A rider opens an assigned order, starts it, then uses **Mark as Delivered** and confirms. The delivered order leaves active work, stays in history, and releases its bag load.
7. Choose **Simulate breakdown** on an operational rider. The disruption appears in the review queue. Generate a proposal, inspect affected orders and suggested target riders, optionally edit and save, then explicitly approve or reject. Assignment and capacity state change only after approval.
8. The **Failure testing** controls can inject a one-time error into the next OCR or proposal operation. Review the resulting error/status and audit event; retry or use the manual address path where applicable.

### Create a login account

There is no public sign-up form. Create accounts from an interactive terminal after the app has started. The command prompts for a password twice, stores only its PBKDF2 hash, and never accepts the password as a command-line argument. Existing usernames and rider links are not overwritten.

Create a local demo rider account for Anna:

```powershell
docker compose exec backend python -m app.cli create-user --role rider --username anna --rider-id 22222222-0000-0000-0000-000000000001
```

Create a dispatcher login:

```powershell
docker compose exec backend python -m app.cli create-user --role dispatcher --username dispatcher
```

The other deterministic demo rider IDs are `22222222-0000-0000-0000-000000000002` (Ben), `22222222-0000-0000-0000-000000000003` (Carla), and `22222222-0000-0000-0000-000000000004` (Derek). The same command can be run in the backend service's interactive shell after it is connected to the production database.

Authentication uses an HTTP-only session cookie (secure on HTTPS) backed by revocable server-side sessions. Only the SHA-256 digest of the random session token is stored. `AUTH_SESSION_TTL_HOURS` defaults to 12. For Render, set `ENVIRONMENT=production`, `CORS_ORIGINS` on the API to the exact frontend origin, and `VITE_API_BASE_URL` on the static site to the API origin without an `/api/v1` suffix. Never place passwords in frontend variables or the repository.

Demo and simulation endpoints are intended for the dispatcher demo. Disable `DEMO_MODE` outside that context. Dispatcher endpoints require a dispatcher session; rider sessions can only access their own dashboard, orders, and delivery actions.

## Realtime and routing

The frontend subscribes to the backend SSE event stream and refreshes authoritative dashboard data after relevant events. The connection state is shown in the header. The backend also exposes service health separately from SSE status.

New-order assignment first excludes riders who are broken/offline, lack enough remaining bag capacity, or have no valid current coordinates. The deterministic score (lower is better) combines Haversine rider-to-pickup distance, the known pickup-to-delivery leg, post-assignment capacity utilization, active assigned/in-transit order count, and a priority bonus. Priority scales are `HIGH (distance 1.5, capacity 0.65, workload 0.5)`, `NORMAL (1, 1, 1)`, and `LOW (0.8, 1.25, 1.5)`. Default base coefficients are pickup 1.0, delivery 1.0, capacity 0.5, workload 0.35; priority bonuses are High 3, Normal 1, Low 0. Rider ID breaks exact ties. This is a straight-line distance score, not a road/traffic ETA. The LLM is not the routing engine. See `backend/app/core/config.py` and `backend/app/services/routing.py` for details.

The dispatcher endpoints `POST /api/v1/orders/assignment-preview` and `POST /api/v1/orders/intake` return the candidate scores and final assignment rationale. Intake requires an `Idempotency-Key` request header; a repeated key with the same payload replays the original order, while reusing it for different details returns `409`. Rider delivery uses `POST /api/v1/rider/me/orders/{order_id}/status` with `{"status":"IN_TRANSIT"}` followed by `{"status":"DELIVERED"}`. Delivery is timestamped and audited; an order remains linked to its completing rider for history, but its weight is removed from active load. Migration `0005_order_intake_delivery` adds customer name, delivery time, and idempotency fields.

## Development and tests

Frontend:

```powershell
cd frontend
npm ci
npm run dev
npm run build
npm run lint
npm test
```

Backend tests in the Compose environment:

```powershell
docker compose exec -T backend pytest -q
docker compose exec -T backend alembic current
```

The API is available at port 8000 and the frontend dev server defaults to Vite's port. Docker is the reproducible path for the complete application.

## Limitations

- There is no self-service registration, password reset, or dispatcher account recovery flow; administrators create accounts through the CLI.
- Demo fixtures are synthetic and use fixed coordinates.
- Mock OCR/LLM/geocoding are intended for local demonstration, not operational decisions.
- Real printed OCR may require model download, significant memory, and additional startup time. Handwriting recognition is not claimed.
- Live Gemini behavior is not verified here. Nominatim is the configured live geocoder, but the supplied handwritten sample produced no usable structured address to query; ambiguous or incomplete addresses can remain unresolved.
- The SSE event bus is process-local and intended for this single backend instance.
