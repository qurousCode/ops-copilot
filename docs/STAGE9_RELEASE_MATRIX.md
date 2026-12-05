# Stage 9 Release Requirements Matrix

Final audit completed against a clean Docker build and fresh PostgreSQL/uploads volumes. The supplied handwritten sample completes real TrOCR processing, but the text is not accurate enough to establish a trusted address. It remains `UNPLACED` without guessed coordinates. This is a documented capability limitation, not a reason to force an unsafe placement.

| # | Requirement | Status | Evidence |
|---:|---|---|---|
| 1 | Docker clean startup | PASS | `docker compose down -v --remove-orphans`, `docker compose build --no-cache`, and `docker compose up -d` completed; services started healthy. |
| 2 | PostgreSQL persistence | PASS | After backend restart, the OCR order, audit records, and image remained available from PostgreSQL/uploads. |
| 3 | Health endpoint | PASS | `GET /health`: status/database `ok`, OCR `ready_trocr_lazy`, demo mode true. |
| 4 | Multiple pickup sources | PASS | Demo reset returned 3 pickup locations. |
| 5 | Capacity enforcement | PASS | Live API accepted a 1,300 g assignment and updated rider load to 4,300 g; rejected an over-capacity assignment with HTTP 409 and kept load at 7,500 g. |
| 6 | Routing | PASS | Full backend suite passed; clean demo map data includes 23 placed delivery orders plus riders and pickups. |
| 7 | Supplied image -> TrOCR -> correct structured address -> Nominatim -> coordinates -> map marker | NOT VERIFIED | Real OCR returned `Darisham` and `Chapre` instead of the expected `Darshan` and `Chapra`. The configured mock structurer returned empty fields; no usable address/location or delivery marker resulted. |
| 8 | OCR confidence | PASS | `0.8634` was persisted and shown as 86%; this score is not calibrated proof of address correctness. |
| 9 | OCR failure handling | PASS | Full OCR regression suite passed, including failure injection and safe unresolved behavior. |
| 10 | OCR retry | PASS | OCR retry endpoint and behavior are covered by passing OCR regression tests. |
| 11 | Manual correction | PASS | Manual correction route/UI is available; regression test confirms manual address bypasses AI and validates paired coordinates. |
| 12 | Low-confidence/unresolved address remains `UNPLACED` | PASS | Real order remains `UNPLACED`; regression tests cover low-confidence results. |
| 13 | No fabricated coordinates | PASS | Real order latitude/longitude remain null; no fallback location was added. |
| 14 | Original image preservation | PASS | Downloaded upload SHA-256 matches supplied image: `9DAB0479A0AA8006ABFEB9C5DBE1EA4278AA7EA21C5F20DFA278EAAA23398516`. |
| 15 | Structured-address validation | PASS | Empty structuring result remained empty, not a demo fallback; schema and malformed-output regression tests passed. |
| 16 | LLM failure handling | PASS | Covered by passing OCR/LLM regression tests. |
| 17 | Rider disruption | PASS | Live API changed rider to `BROKEN` and created an open disruption. |
| 18 | Candidate generation | PASS | Live API generated candidate changes for eligible orders. |
| 19 | Proposal creation | PASS | Live API created reassignment proposals. |
| 20 | Pending proposal state | PASS | New proposal status was `PENDING`. |
| 21 | Proposal leaves live state unchanged until approval | PASS | Live order assignment was unchanged after proposal edit and after rejection. |
| 22 | Dispatcher edit | PASS | Live proposal edit succeeded without changing order assignment. |
| 23 | Dispatcher reject | PASS | Live proposal became `REJECTED`; assignment remained unchanged. |
| 24 | Dispatcher approve | PASS | A second live proposal became `APPROVED`; two orders moved to Carla and her load became 11,500 g. |
| 25 | Approval-time revalidation | PASS | Stale live proposal approval returned HTTP 409. |
| 26 | Atomic reassignment | PASS | After stale approval rejection, other proposed order assignments and target rider load remained unchanged. |
| 27 | Rollback | PASS | Covered by full backend transactional regression suite. |
| 28 | Auditability | PASS | OCR audit includes image upload, start, completion with raw text/confidence/provider, structuring provider/result, and geocoding failure. |
| 29 | SSE/realtime | PASS | Live SSE delivered `RIDER_UPDATED` after a state-changing API request; reconnect behavior is implemented by browser `EventSource` and was verified in the prior Stage 9 browser audit. |
| 30 | Map visibility | PASS | Frontend served successfully; dashboard includes 23 placed demo orders. The unresolved OCR order has no delivery coordinates/marker. |
| 31 | Deterministic demo reset | PASS | Fresh reset returned exactly 4 riders, 3 pickup locations, and 24 orders. |
| 32 | Frontend runtime | PASS | Fresh production frontend returned HTTP 200 and reflected the backend API; it remained available after backend restart. |
| 33 | README correctness | PASS | README documents real TrOCR, both model choices and limitations, safe `UNPLACED` handling, manual correction, Nominatim, test mocks, and Docker startup. |
| 34 | Docker reproducibility | PASS | Clean no-cache build completed from current source; runtime configuration selected handwritten TrOCR and Nominatim. |
| 35 | Restart resilience | PASS | Backend restart preserved order, audit, and uploaded image; backend health and frontend HTTP recovered. |

## Final real OCR run

- Image: `C:\ParcelOps\ops-copilot\printed_addrest_test.jpeg`, supplied 1280 x 222 handwritten JPEG. No synthetic image was used.
- Runtime: `TrOCROCRProvider`, model `microsoft/trocr-base-handwritten`; `NominatimGeocoderProvider`; `LLM_PROVIDER=mock`.
- OCR text: `Darisham Nagar , Salempur , Chapre , Bihar`.
- Confidence: `0.8634`; status `SUCCEEDED`.
- Expected reading from the image: approximately `Darshan Nagar, Salempur, Chapra, Bihar`. The incorrect proper names prevent automatic address resolution from being treated as reliable.
- Structured address: house number, street, locality, city, state, and postal code are null. The mock structurer returned no fallback address.
- Geocoding: Nominatim is configured, but no usable structured query was available; no location or coordinates were returned.
- Order: `33333333-0000-0000-0000-000000000024`, status `UNPLACED`, latitude/longitude null, no delivery marker.
- Image/audit: upload remains byte-for-byte available. Audit records the upload, OCR text/confidence/provider, structuring provider/result, and geocoding failure.
- Checks: clean Docker build/start; Alembic `0003_bag_capacity_disruption (head)`; `docker compose exec -T backend pytest -v` -> 227 passed, 1 optional integration skipped. The opt-in real-image OCR suite was also run explicitly -> 29 passed. Backend Ruff, frontend lint, and frontend build passed. Pytest selects deterministic mock OCR/geocoder/LLM internally; the Compose runtime remains configured for TrOCR and Nominatim.

**Final release status: FINALIZED FOR HACKATHON WITH DOCUMENTED OCR LIMITATION.** Requirement 7 remains `NOT VERIFIED`; the supplied handwriting sample is processed safely, may remain `UNPLACED`, and needs manual correction. No coordinates were fabricated.
