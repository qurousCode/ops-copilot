# Ops Copilot for Disrupted Deliveries — API Specification

## 0. API Principles

Base URL:

```text
/api/v1
```

Transport:
- JSON for normal APIs;
- `multipart/form-data` for image upload;
- SSE for realtime stream.

All IDs are opaque strings/UUIDs.

All mutation endpoints must return the resulting authoritative server state.

Never expose database models directly; use Pydantic response schemas.

AI output is never directly trusted. Any AI-generated object must pass schema and business-rule validation before it can be stored/used.

---

## 1. Common Enums

### OrderStatus

```json
["UNPLACED", "UNASSIGNED", "ASSIGNED", "IN_TRANSIT", "DELIVERED", "FAILED"]
```

### RiderStatus

```json
["AVAILABLE", "BUSY", "BROKEN", "OFFLINE"]
```

### Priority

```json
["LOW", "NORMAL", "HIGH"]
```

### OCRStatus

```json
["NOT_PROCESSED", "PROCESSING", "SUCCEEDED", "LOW_CONFIDENCE", "FAILED", "MANUAL"]
```

### ProposalStatus

```json
["PENDING", "APPROVED", "REJECTED", "INVALID", "EXPIRED"]
```

---

## 2. Standard Error Format

Every expected API error should follow:

```json
{
  "error": {
    "code": "CAPACITY_EXCEEDED",
    "message": "Rider does not have enough remaining capacity.",
    "details": {}
  }
}
```

Suggested error codes:

```text
VALIDATION_ERROR
NOT_FOUND
INVALID_STATE
CAPACITY_EXCEEDED
PROPOSAL_NOT_PENDING
STALE_PROPOSAL
AI_PROVIDER_ERROR
AI_VALIDATION_ERROR
OCR_FAILED
OCR_LOW_CONFIDENCE
GEOCODING_FAILED
TRANSACTION_FAILED
```

Do not return stack traces to the frontend.

---

## 3. Health

### GET `/health`

Returns service health.

Response:

```json
{
  "status": "ok",
  "database": "ok",
  "ocr": "ready",
  "llm": "ready",
  "demo_mode": false
}
```

HTTP 200 if application is running. Individual dependencies may report degraded state without crashing the service.

---

## 4. Riders

### GET `/riders`

Returns current riders.

Response:

```json
{
  "items": [
    {
      "id": "r1",
      "name": "Rider A",
      "capacity_g": 10000,
      "current_load_g": 6200,
      "remaining_capacity_g": 3800,
      "status": "BUSY",
      "lat": 23.7957,
      "lng": 86.4304
    }
  ]
}
```

### GET `/riders/{rider_id}`

Returns rider details including active order summary.

### POST `/riders/{rider_id}/simulate-breakdown`

For demo/simulation.

Request:

```json
{
  "reason": "VEHICLE_BREAKDOWN"
}
```

Behavior:
- mark rider `BROKEN`;
- create disruption record;
- do NOT reassign orders automatically;
- emit `RIDER_UPDATED` and `DISRUPTION_CREATED` events.

Response:

```json
{
  "rider": { "...": "..." },
  "disruption": {
    "id": "d1",
    "rider_id": "r2",
    "type": "VEHICLE_BREAKDOWN",
    "status": "OPEN"
  }
}
```

### POST `/riders/{rider_id}/restore`

Restore a `BROKEN` rider after the dispatcher confirms they can return to service.

Behavior:
- mark the rider `AVAILABLE`;
- resolve all open disruptions for that rider and set `resolved_at`;
- invalidate pending proposals attached to those disruptions so stale recommendations cannot be approved;
- preserve existing order assignments and rider load;
- write audit events and emit `RIDER_UPDATED`, `DISRUPTION_UPDATED`, and `PROPOSAL_UPDATED` events.

Returns the updated rider, resolved disruption records, and IDs of invalidated proposals. Returns `409 INVALID_STATE` if the rider is not currently `BROKEN`.

---

## 5. Pickup Locations

### GET `/pickup-locations`

Response:

```json
{
  "items": [
    {
      "id": "p1",
      "name": "Store A",
      "address": "...",
      "lat": 23.79,
      "lng": 86.43
    }
  ]
}
```

### POST `/pickup-locations`

Request:

```json
{
  "name": "Store A",
  "address": "...",
  "lat": 23.79,
  "lng": 86.43
}
```

---

## 6. Orders

### GET `/orders`

Query parameters:

```text
q                 partial ID/customer/address/rider-name search
status
rider_id
rider_status       AVAILABLE | BUSY | BROKEN | OFFLINE
priority
pickup_location_id
assignment_state   ASSIGNED | UNASSIGNED
min_weight_g
max_weight_g
created_from       ISO 8601 timestamp with timezone
created_to         ISO 8601 timestamp with timezone
sort_by            newest | oldest | priority_high | priority_low |
                   weight_high | weight_low | rider | status
limit              1..200 (default 50)
offset             zero-based (default 0)
```

Filters combine with AND. Search checks order ID, customer name, delivery
address, and assigned rider name. Sorting uses an allow-list and stable
secondary keys. The response includes `total`, `limit`, and `offset` metadata.

Response:

```json
{
  "items": [
    {
      "id": "o101",
      "pickup_location_id": "p1",
      "raw_address": "12 Ramakrishna Road",
      "structured_address": {
        "house_number": "12",
        "street": "Ramakrishna Road",
        "locality": null,
        "city": "Dhanbad",
        "state": "Jharkhand",
        "postal_code": null
      },
      "latitude": 23.80,
      "longitude": 86.44,
      "weight_g": 2500,
      "priority": "HIGH",
      "status": "ASSIGNED",
      "assigned_rider_id": "r1",
      "ocr_status": "SUCCEEDED",
      "ocr_confidence": 0.94,
      "source_image_path": "/uploads/o101.jpg",
      "created_at": "2026-09-30T10:00:00Z",
      "updated_at": "2026-09-30T10:05:00Z"
    }
  ],
  "total": 1,
  "limit": 50,
  "offset": 0
}
```

### GET `/orders/{order_id}`

Returns one complete order.

### GET `/orders/{order_id}/details`

Returns the order with its current pickup record, assigned rider status and
capacity, the recorded assignment explanation where available, verified
straight-line rider-to-pickup and pickup-to-delivery distances, and up to 100
newest order audit entries. Missing coordinates produce a `null` distance.

### PATCH `/orders/{order_id}`

Dispatcher-only edit of mutable order fields. `expected_updated_at` is required
and must match the timestamp returned by the order details endpoint. A stale
timestamp returns `409 STALE_ORDER`. Supported fields are `customer_name`,
`raw_address`, paired `latitude`/`longitude` (or both `null`), `weight_g`,
`priority`, `pickup_location_id`, and optional `confirm_location` (defaults to
`false`). Unknown fields such as status and rider ID
are rejected. The pickup must exist, coordinate ranges are validated, and
coordinates on a placed/assigned order cannot be cleared. An unplaced order
with newly confirmed coordinates makes the valid `UNPLACED` to `UNASSIGNED`
transition. `IN_TRANSIT`, `DELIVERED`, and `FAILED` orders are read-only here.

For an `ASSIGNED` order, the backend locks the order and rider, checks projected
bag load, updates the rider load by the weight delta, and rejects over-capacity
or inconsistent load state. Every meaningful edit records old/new values and
dispatcher identity in the existing audit log. An `ORDER_UPDATED` SSE event is
emitted; rider capacity changes also emit `RIDER_UPDATED`. Assignment remains
unchanged. If delivery text changes but saved coordinates do not, the dispatcher
must explicitly confirm those coordinates still match or provide newly verified
coordinates. Details show the refreshed straight-line distance legs; they are
not road or traffic ETAs. Reassignment continues through an open-disruption proposal and the
existing explicit approval endpoint.

### POST `/orders`

Create typed order.

Request:

```json
{
  "pickup_location_id": "p1",
  "raw_address": "12 Ramakrishna Road, Dhanbad",
  "weight_g": 2500,
  "priority": "HIGH",
  "latitude": 23.80,
  "longitude": 86.44
}
```

Rules:
- if coordinates are absent and the order is not yet resolved, create as `UNPLACED`;
- otherwise create as `UNASSIGNED`;
- never invent missing coordinates.

Response: created order object.

### POST `/orders/assignment-preview`

Preview eligible riders for a proposed intake without changing database state.
The request uses the same pickup, weight, priority, and optional paired delivery
coordinates as intake. The response returns feasible candidates in deterministic
score order, rejection reasons, each candidate's active-order count, capacity
after assignment, distances, score, and explanation.

### POST `/orders/intake`

Create a dispatcher order and assign it in one database transaction.

Required header:

```text
Idempotency-Key: <unique request key, 16-64 characters>
```

Request:

```json
{
  "customer_name": "Riya Das",
  "raw_address": "22 Example Road",
  "pickup_location_id": "p1",
  "weight_g": 700,
  "priority": "NORMAL",
  "latitude": 23.80,
  "longitude": 86.44,
  "selected_rider_id": null
}
```

`selected_rider_id` is optional. If set, the backend rechecks current rider
availability and bag capacity. Coordinates must be supplied as a pair. If they
are absent, the order is retained as `UNPLACED` for confirmed address review;
the system does not guess a location or assign it. With verified coordinates,
the backend creates, assigns, updates load, writes audit details, and emits SSE
events before returning the order and assignment explanation. Repeating the
same key and payload returns the original order; a different payload with that
key returns `409 IDEMPOTENCY_KEY_REUSED`.

Initial assignment excludes `BROKEN`/`OFFLINE` riders, insufficient capacity,
and missing/non-finite rider coordinates. It deterministically scores Haversine
rider-to-pickup distance, the known pickup-to-delivery leg, post-assignment
capacity utilization, active `ASSIGNED`/`IN_TRANSIT` order count, and priority.
Default base coefficients are pickup `1.0`, delivery `1.0`, capacity `0.5`,
workload `0.35`; priority distance/capacity/workload factors are HIGH
`1.5/0.65/0.5`, NORMAL `1/1/1`, LOW `0.8/1.25/1.5`; bonuses are HIGH `3`,
NORMAL `1`, LOW `0`. Lower score wins; rider ID breaks exact ties. These are
straight-line distances, not road or traffic ETAs. The assignment is stable
after creation; only explicit authorized reassignment changes its rider.

### POST `/orders/{order_id}/assign`

Deterministic/manual assignment.

Request:

```json
{
  "rider_id": "r1"
}
```

Server must revalidate:
- order exists;
- rider exists and is operational;
- order is assignable;
- sufficient capacity.

On success:
- update assignment;
- update rider load;
- create audit event;
- emit order/rider events.

On capacity failure return:

```text
409 CAPACITY_EXCEEDED
```

### POST `/orders/{order_id}/status`

Request:

```json
{
  "status": "IN_TRANSIT"
}
```

Backend must enforce valid state transitions.

Dispatcher transitions follow the common order state machine. Authenticated
riders use their scoped dashboard action below; they can move only their own
orders from `ASSIGNED` to `IN_TRANSIT`, then to `DELIVERED`.

### GET `/rider/me/dashboard`

Returns only the authenticated rider's active orders, delivered/failed history,
and current capacity snapshot.

### POST `/rider/me/orders/{order_id}/status`

Authenticated rider action. The order must belong to the rider. Delivery is
allowed only from `IN_TRANSIT`; it records `delivered_at`, preserves
`assigned_rider_id` and `completed_by_rider_id`, releases the existing capacity
load, records audit events, and broadcasts order/rider SSE updates. The order
remains in the database/history and is excluded from the active order list.

### POST `/orders/{order_id}/fail`

Request:

```json
{
  "reason": "CUSTOMER_UNAVAILABLE"
}
```

Marks the order `FAILED` and records the reason in audit details.

---

## 7. OCR / Image Intake

### POST `/orders/{order_id}/address-image`

Content type:

```text
multipart/form-data
```

Form field:

```text
file
```

Behavior:
1. validate image type/size;
2. persist original image;
3. set OCR status `PROCESSING`;
4. run OCR;
5. save raw OCR text and confidence/status;
6. if valid/high confidence, send text to address-structuring LLM;
7. validate structured address;
8. resolve coordinates through geocoder or trusted/manual flow;
9. produce `PLACED` or `UNPLACED` outcome;
10. emit audit/realtime events.

Response example:

```json
{
  "order": {
    "id": "o101",
    "ocr_status": "SUCCEEDED",
    "ocr_text": "12 Ramakrishna Road, Dhanbad",
    "ocr_confidence": 0.94,
    "status": "UNASSIGNED"
  },
  "structured_address": {
    "house_number": "12",
    "street": "Ramakrishna Road",
    "locality": null,
    "city": "Dhanbad",
    "state": "Jharkhand",
    "postal_code": null
  }
}
```

### POST `/orders/{order_id}/ocr/retry`

Retry the OCR/processing pipeline using the preserved image.

Never delete previous audit history.

### POST `/orders/{order_id}/manual-address`

Request:

```json
{
  "raw_address": "12 Ramakrishna Road, Dhanbad",
  "structured_address": {
    "house_number": "12",
    "street": "Ramakrishna Road",
    "locality": null,
    "city": "Dhanbad",
    "state": "Jharkhand",
    "postal_code": null
  },
  "latitude": 23.80,
  "longitude": 86.44
}
```

Actor is dispatcher/manual.

Behavior:
- mark OCR status `MANUAL`;
- resolve the order state to `UNASSIGNED` if location is valid;
- preserve prior OCR text and image;
- create audit entry.

---

## 8. Disruption Proposal APIs

### POST `/disruptions/{disruption_id}/proposal`

Generate a reassignment proposal.

Request:

```json
{
  "force_regenerate": false
}
```

Server behavior:
1. load current disruption/rider/order state;
2. determine affected orders;
3. calculate feasible candidate riders deterministically;
4. send relevant context to LLM;
5. validate LLM JSON;
6. validate business constraints;
7. save proposal as `PENDING`;
8. DO NOT modify live order assignments.

Response:

```json
{
  "proposal": {
    "id": "pr101",
    "type": "REASSIGNMENT",
    "status": "PENDING",
    "source_rider_id": "r2",
    "affected_orders": ["o103", "o104"],
    "proposed_changes": [
      {
        "order_id": "o103",
        "from_rider_id": "r2",
        "to_rider_id": "r1"
      },
      {
        "order_id": "o104",
        "from_rider_id": "r2",
        "to_rider_id": "r3"
      }
    ],
    "reasoning": "Preserves high-priority delivery and respects capacity.",
    "warnings": [],
    "confidence": 0.86
  }
}
```

### GET `/proposals`

Query parameters:

```text
status
source_rider_id
```

Returns proposals.

### GET `/proposals/{proposal_id}`

Returns complete proposal including proposed changes and validation metadata.

### PATCH `/proposals/{proposal_id}`

Dispatcher edits a pending proposal.

Request example:

```json
{
  "proposed_changes": [
    {
      "order_id": "o103",
      "from_rider_id": "r2",
      "to_rider_id": "r3"
    }
  ],
  "dispatcher_note": "Move high-priority order to rider closer to destination."
}
```

Rules:
- only `PENDING` proposals are editable;
- validate structural correctness;
- do not modify live order state;
- record dispatcher edit in audit log.

### POST `/proposals/{proposal_id}/approve`

This is the only endpoint that can commit a reassignment proposal.

Request:

```json
{
  "dispatcher_note": "Approved after capacity review."
}
```

Approval transaction:
1. lock/reload proposal;
2. lock/reload affected orders;
3. lock/reload affected riders;
4. ensure proposal is still `PENDING`;
5. revalidate all order states;
6. revalidate all rider capacities;
7. revalidate all assignments;
8. apply every reassignment atomically;
9. recalculate rider loads;
10. create audit records;
11. mark proposal `APPROVED`;
12. commit;
13. emit realtime events.

Success response:

```json
{
  "proposal": {
    "id": "pr101",
    "status": "APPROVED"
  },
  "updated_orders": ["o103", "o104"],
  "updated_riders": ["r1", "r2", "r3"]
}
```

Failure response example:

```json
{
  "error": {
    "code": "STALE_PROPOSAL",
    "message": "The current order/rider state no longer matches this proposal.",
    "details": {
      "order_id": "o103"
    }
  }
}
```

No partial change is allowed on failure.

### POST `/proposals/{proposal_id}/reject`

Request:

```json
{
  "dispatcher_note": "Target rider no longer available."
}
```

Behavior:
- mark proposal `REJECTED`;
- leave live assignments unchanged;
- create audit event;
- emit event.

---

## 9. Audit APIs

### GET `/audit`

Query parameters:

```text
entity_type
entity_id
action
limit
offset
```

Response:

```json
{
  "items": [
    {
      "id": "a1",
      "entity_type": "ORDER",
      "entity_id": "o103",
      "action": "OCR_COMPLETED",
      "actor_type": "AI",
      "details": {
        "ocr_text": "12 Ramakrishna Road",
        "confidence": 0.94
      },
      "created_at": "2026-09-30T10:04:00Z"
    }
  ],
  "total": 1
}
```

Audit records should be append-only from the application perspective.

---

## 10. Map/Dashboard Aggregate API

### GET `/dashboard`

Return all information needed for initial dashboard hydration in one call to reduce frontend request count.

Response:

```json
{
  "riders": [],
  "pickup_locations": [],
  "orders": [],
  "pending_proposals": [],
  "recent_audit": [],
  "system_health": {}
}
```

The frontend should use this once on startup and then consume SSE for incremental updates.

---

## 11. Realtime SSE

### GET `/events/stream`

Content type:

```text
text/event-stream
```

Event format:

```text
event: ORDER_UPDATED
data: {"order_id":"o101","status":"ASSIGNED"}

```

Supported event types:

```text
RIDER_UPDATED
ORDER_UPDATED
ORDER_ASSIGNED
DISRUPTION_CREATED
PROPOSAL_CREATED
PROPOSAL_UPDATED
PROPOSAL_APPROVED
PROPOSAL_REJECTED
OCR_UPDATED
AUDIT_CREATED
SYSTEM_HEALTH_CHANGED
```

Events are notifications; the frontend should trust the authoritative API payload/state rather than inventing business state locally.

---

## 12. Demo / Simulation APIs

### POST `/demo/reset`

Reset to deterministic seeded state.

Response:

```json
{
  "status": "reset",
  "riders": 4,
  "pickup_locations": 3,
  "orders": 25
}
```

### POST `/demo/failure/ocr`

Enable the next OCR call to fail deterministically.

### POST `/demo/failure/llm`

Enable the next LLM call to fail deterministically.

### GET `/demo/state`

Returns current demo/scenario state.

These endpoints are for local/demo use and may be disabled in production with configuration.

---

## 13. Structured Address Schema

The LLM must produce exactly this logical shape:

```json
{
  "house_number": "12",
  "street": "Ramakrishna Road",
  "locality": null,
  "city": "Dhanbad",
  "state": "Jharkhand",
  "postal_code": null
}
```

All fields are strings or null.

The LLM is not authoritative for latitude/longitude.

---

## 14. Reassignment Proposal Schema

The LLM must produce:

```json
{
  "affected_orders": ["o103", "o104"],
  "recommended_assignments": [
    {
      "order_id": "o103",
      "recommended_rider_id": "r1",
      "reason": "Closest feasible rider with sufficient capacity."
    }
  ],
  "reasoning": "Short explanation of the overall plan.",
  "warnings": [],
  "confidence": 0.86
}
```

Backend converts this into the persisted proposal model after validating it.

The LLM must not return executable SQL, API calls, or free-form commands.

---

## 15. Idempotency / Retry Expectations

Retries must not create duplicate business effects.

At minimum:
- repeated OCR retry updates one order's processing state rather than creating duplicate orders;
- repeated proposal generation may create a new proposal only if explicitly requested, otherwise reuse the current pending proposal;
- approving an already approved proposal must return a safe `INVALID_STATE`/idempotent response and must not reapply assignments;
- demo reset may intentionally reset state.

---

## 16. HTTP Status Guidance

```text
200 OK             successful read/update
201 Created        successful creation
202 Accepted       optional for long-running async AI processing
400 Bad Request    malformed request
404 Not Found      entity missing
409 Conflict       stale state/capacity/duplicate business conflict
422 Unprocessable  schema/domain validation error
500 Internal       unexpected server failure
503 Unavailable    optional dependency/service unavailable
```

For AI failures, prefer a controlled domain response with persisted status rather than a generic 500 whenever the application can safely continue.

---

## 17. Frontend API Integration Rules

Frontend must:
- use typed API client functions;
- centralize API URL/configuration;
- display backend error messages safely;
- never calculate authoritative rider loads locally;
- never locally commit reassignment before approval response;
- refresh authoritative data after approval/rejection errors;
- subscribe to SSE after initial dashboard load.

Suggested client modules:

```text
api/client.ts
api/dashboard.ts
api/orders.ts
api/riders.ts
api/proposals.ts
api/ocr.ts
api/audit.ts
api/events.ts
```

---

## 18. API Acceptance Tests

The implementation is not complete until tests prove:

1. cannot assign overweight order;
2. unassignable order stays visible;
3. OCR image is preserved after failure;
4. OCR failure produces explicit error status;
5. low confidence does not create guessed placement;
6. malformed LLM output is rejected;
7. proposal generation leaves assignments unchanged;
8. proposal edit leaves assignments unchanged;
9. proposal rejection leaves assignments unchanged;
10. valid approval changes all intended orders atomically;
11. stale approval changes nothing;
12. insufficient target capacity changes nothing;
13. duplicate approval cannot reapply assignments;
14. audit trail records proposal and dispatcher actions;
15. SSE event is emitted after committed changes;
16. demo reset is deterministic.

This API specification is authoritative for frontend/backend contracts. Any deviation must be deliberate, documented, and reflected in tests and README.
