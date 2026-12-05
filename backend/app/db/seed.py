"""
Demo / seed data.

Fixtures are deterministic: the same UUIDs and coordinates every time.
Do NOT invent real addresses, real riders, or real historical incidents.
All names/addresses are clearly marked as DEMO data.

Demonstrates:
  - Multiple pickup locations (3 stores)
  - Multiple riders with different capacities and positions
  - Orders spanning all statuses
  - Capacity limits exercised
  - One unassigned order (no feasible rider scenario)
  - Multiple orders per rider
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.domain import Order, PickupLocation, Rider
from app.models.enums import ActorType, OCRStatus, OrderStatus, Priority, RiderStatus
from app.services.audit import log_order_created, log_rider_created

# ── Fixed IDs (deterministic) ──────────────────────────────────────────────────
# Using fixed UUIDs so seed is idempotent when re-run after truncation.

PICKUP_IDS = {
    "alpha_store":   "11111111-0000-0000-0000-000000000001",
    "beta_warehouse": "11111111-0000-0000-0000-000000000002",
    "gamma_depot":   "11111111-0000-0000-0000-000000000003",
}

RIDER_IDS = {
    "rider_anna":   "22222222-0000-0000-0000-000000000001",
    "rider_ben":    "22222222-0000-0000-0000-000000000002",
    "rider_carla":  "22222222-0000-0000-0000-000000000003",
    "rider_derek":  "22222222-0000-0000-0000-000000000004",
}

ORDER_ID_PREFIX = "33333333-0000-0000-0000-"
ORDER_IDS = {
    "order_01": "33333333-0000-0000-0000-000000000001",
    "order_02": "33333333-0000-0000-0000-000000000002",
    "order_03": "33333333-0000-0000-0000-000000000003",
    "order_04": "33333333-0000-0000-0000-000000000004",
    "order_05": "33333333-0000-0000-0000-000000000005",
    "order_06": "33333333-0000-0000-0000-000000000006",
    "order_07": "33333333-0000-0000-0000-000000000007",
    "order_08": "33333333-0000-0000-0000-000000000008",
}

# ── Pickup locations ───────────────────────────────────────────────────────────
# Using demo coordinates in a fictional city grid.

PICKUP_LOCATIONS = [
    dict(
        id=PICKUP_IDS["alpha_store"],
        name="[DEMO] Alpha Store",
        address="1 Alpha Street, Demo City, DC 10001",
        lat=12.9716,
        lng=77.5946,
    ),
    dict(
        id=PICKUP_IDS["beta_warehouse"],
        name="[DEMO] Beta Warehouse",
        address="55 Beta Road, Demo City, DC 10002",
        lat=12.9784,
        lng=77.6408,
    ),
    dict(
        id=PICKUP_IDS["gamma_depot"],
        name="[DEMO] Gamma Depot",
        address="100 Gamma Avenue, Demo City, DC 10003",
        lat=12.9352,
        lng=77.6245,
    ),
]

# ── Riders ─────────────────────────────────────────────────────────────────────
# capacity_g: max bag capacity in grams
# Positions near the pickup locations for realistic routing scores.

RIDERS = [
    dict(
        id=RIDER_IDS["rider_anna"],
        name="[DEMO] Anna",
        capacity_g=10_000,   # 10 kg
        current_load_g=3_000,  # pre-loaded with demo orders
        status=RiderStatus.BUSY,
        lat=12.9720,
        lng=77.5950,
    ),
    dict(
        id=RIDER_IDS["rider_ben"],
        name="[DEMO] Ben",
        capacity_g=8_000,    # 8 kg
        current_load_g=7_500,  # nearly full — demonstrates capacity edge case
        status=RiderStatus.BUSY,
        lat=12.9800,
        lng=77.6420,
    ),
    dict(
        id=RIDER_IDS["rider_carla"],
        name="[DEMO] Carla",
        capacity_g=12_000,   # 12 kg
        current_load_g=4_000,
        status=RiderStatus.BUSY,
        lat=12.9360,
        lng=77.6250,
    ),
    dict(
        id=RIDER_IDS["rider_derek"],
        name="[DEMO] Derek",
        capacity_g=5_000,    # 5 kg — small capacity
        current_load_g=5_000,  # FULL — zero remaining
        status=RiderStatus.BUSY,
        lat=12.9600,
        lng=77.6100,
    ),
]

# ── Orders ─────────────────────────────────────────────────────────────────────

ORDERS = [
    # Assigned to Anna (3000g load)
    dict(
        id=ORDER_IDS["order_01"],
        pickup_location_id=PICKUP_IDS["alpha_store"],
        raw_address="[DEMO] 10 First Lane, Demo City",
        latitude=12.9650,
        longitude=77.5800,
        weight_g=2_000,
        priority=Priority.HIGH,
        status=OrderStatus.ASSIGNED,
        assigned_rider_id=RIDER_IDS["rider_anna"],
        ocr_status=OCRStatus.NOT_PROCESSED,
    ),
    dict(
        id=ORDER_IDS["order_02"],
        pickup_location_id=PICKUP_IDS["alpha_store"],
        raw_address="[DEMO] 22 Second Street, Demo City",
        latitude=12.9700,
        longitude=77.5900,
        weight_g=1_000,
        priority=Priority.NORMAL,
        status=OrderStatus.ASSIGNED,
        assigned_rider_id=RIDER_IDS["rider_anna"],
        ocr_status=OCRStatus.NOT_PROCESSED,
    ),
    # In-transit with Anna
    dict(
        id=ORDER_IDS["order_03"],
        pickup_location_id=PICKUP_IDS["beta_warehouse"],
        raw_address="[DEMO] 33 Third Avenue, Demo City",
        latitude=12.9850,
        longitude=77.6300,
        weight_g=1_000,  # note: counts toward Anna's 3000g load shown above
        # Actually this one belongs to Ben's 7500g load:
        # Reassigning for consistency: order_03 is Ben's IN_TRANSIT
        priority=Priority.NORMAL,
        status=OrderStatus.IN_TRANSIT,
        assigned_rider_id=RIDER_IDS["rider_ben"],
        ocr_status=OCRStatus.NOT_PROCESSED,
    ),
    # Assigned to Ben (7500g total across orders)
    dict(
        id=ORDER_IDS["order_04"],
        pickup_location_id=PICKUP_IDS["beta_warehouse"],
        raw_address="[DEMO] 44 Fourth Boulevard, Demo City",
        latitude=12.9820,
        longitude=77.6380,
        weight_g=6_500,
        priority=Priority.HIGH,
        status=OrderStatus.ASSIGNED,
        assigned_rider_id=RIDER_IDS["rider_ben"],
        ocr_status=OCRStatus.NOT_PROCESSED,
    ),
    # Unassigned (available for routing)
    dict(
        id=ORDER_IDS["order_05"],
        pickup_location_id=PICKUP_IDS["gamma_depot"],
        raw_address="[DEMO] 55 Fifth Road, Demo City",
        latitude=12.9400,
        longitude=77.6200,
        weight_g=2_000,
        priority=Priority.NORMAL,
        status=OrderStatus.UNASSIGNED,
        assigned_rider_id=None,
        ocr_status=OCRStatus.NOT_PROCESSED,
    ),
    # Unassigned — too heavy for remaining riders (demonstrates no-feasible-rider)
    dict(
        id=ORDER_IDS["order_06"],
        pickup_location_id=PICKUP_IDS["gamma_depot"],
        raw_address="[DEMO] 66 Sixth Circle, Demo City",
        latitude=12.9380,
        longitude=77.6220,
        weight_g=999_999,  # impossibly heavy → no rider can take it
        priority=Priority.LOW,
        status=OrderStatus.UNASSIGNED,
        assigned_rider_id=None,
        ocr_status=OCRStatus.NOT_PROCESSED,
    ),
    # Delivered (terminal)
    dict(
        id=ORDER_IDS["order_07"],
        pickup_location_id=PICKUP_IDS["alpha_store"],
        raw_address="[DEMO] 77 Seventh Way, Demo City",
        latitude=12.9600,
        longitude=77.5700,
        weight_g=500,
        priority=Priority.LOW,
        status=OrderStatus.DELIVERED,
        assigned_rider_id=None,  # no longer assigned after delivery
        ocr_status=OCRStatus.NOT_PROCESSED,
    ),
    # Failed (terminal)
    dict(
        id=ORDER_IDS["order_08"],
        pickup_location_id=PICKUP_IDS["beta_warehouse"],
        raw_address="[DEMO] 88 Eighth Place, Demo City",
        latitude=12.9890,
        longitude=77.6450,
        weight_g=750,
        priority=Priority.NORMAL,
        status=OrderStatus.FAILED,
        assigned_rider_id=None,
        ocr_status=OCRStatus.NOT_PROCESSED,
    ),
]

# Additional fixed synthetic fixtures bring demo reset to 24 orders. The
# assigned weights exactly match each rider's current_load_g; remaining records
# exercise unassigned, terminal, and unresolved address states.
EXTRA_DEMO_ORDERS = [
    (9, "alpha_store", "09 Ninth Street", 12.9660, 77.5880, 1000, Priority.NORMAL, OrderStatus.ASSIGNED, "rider_carla"),
    (10, "beta_warehouse", "10 Tenth Road", 12.9810, 77.6360, 1500, Priority.HIGH, OrderStatus.ASSIGNED, "rider_carla"),
    (11, "gamma_depot", "11 Eleventh Lane", 12.9420, 77.6230, 1000, Priority.LOW, OrderStatus.ASSIGNED, "rider_carla"),
    (12, "alpha_store", "12 Twelfth Avenue", 12.9690, 77.5990, 500, Priority.NORMAL, OrderStatus.ASSIGNED, "rider_carla"),
    (13, "gamma_depot", "13 Thirteenth Road", 12.9390, 77.6210, 2000, Priority.HIGH, OrderStatus.ASSIGNED, "rider_derek"),
    (14, "beta_warehouse", "14 Fourteenth Street", 12.9790, 77.6420, 2000, Priority.NORMAL, OrderStatus.ASSIGNED, "rider_derek"),
    (15, "alpha_store", "15 Fifteenth Lane", 12.9670, 77.5920, 1000, Priority.LOW, OrderStatus.ASSIGNED, "rider_derek"),
    (16, "alpha_store", "16 Sixteenth Street", 12.9640, 77.5860, 850, Priority.HIGH, OrderStatus.UNASSIGNED, None),
    (17, "beta_warehouse", "17 Seventeenth Road", 12.9840, 77.6390, 1300, Priority.NORMAL, OrderStatus.UNASSIGNED, None),
    (18, "gamma_depot", "18 Eighteenth Avenue", 12.9370, 77.6270, 1700, Priority.LOW, OrderStatus.UNASSIGNED, None),
    (19, "alpha_store", "19 Nineteenth Lane", 12.9730, 77.6020, 2400, Priority.HIGH, OrderStatus.UNASSIGNED, None),
    (20, "beta_warehouse", "20 Twentieth Street", 12.9860, 77.6440, 700, Priority.LOW, OrderStatus.DELIVERED, None),
    (21, "gamma_depot", "21 Twenty-first Road", 12.9410, 77.6190, 1200, Priority.NORMAL, OrderStatus.DELIVERED, None),
    (22, "alpha_store", "22 Twenty-second Avenue", 12.9680, 77.5960, 900, Priority.NORMAL, OrderStatus.FAILED, None),
    (23, "beta_warehouse", "23 Twenty-third Lane", 12.9830, 77.6350, 1500, Priority.HIGH, OrderStatus.FAILED, None),
    (24, "gamma_depot", "24 Twenty-fourth Circle", None, None, 1100, Priority.LOW, OrderStatus.UNPLACED, None),
]

for number, pickup_key, address, lat, lng, weight, priority, status, rider_key in EXTRA_DEMO_ORDERS:
    order_key = f"order_{number:02d}"
    order_id = f"{ORDER_ID_PREFIX}{number:012d}"
    ORDER_IDS[order_key] = order_id
    ORDERS.append({
        "id": order_id,
        "pickup_location_id": PICKUP_IDS[pickup_key],
        "raw_address": f"[DEMO] {address}, Demo City",
        "latitude": lat,
        "longitude": lng,
        "weight_g": weight,
        "priority": priority,
        "status": status,
        "assigned_rider_id": RIDER_IDS[rider_key] if rider_key else None,
        "ocr_status": OCRStatus.NOT_PROCESSED,
    })


def load_seed_data(db: Session, *, skip_if_exists: bool = True) -> dict:
    """
    Insert demo fixtures into the database.

    Parameters
    ----------
    db             : SQLAlchemy session (caller must commit).
    skip_if_exists : If True, skip loading when any PickupLocation already exists.

    Returns
    -------
    dict with counts of inserted records.
    """
    if skip_if_exists:
        existing = db.query(PickupLocation).first()
        if existing is not None:
            return {"skipped": True, "reason": "seed data already loaded"}

    counts = {"pickup_locations": 0, "riders": 0, "orders": 0}

    # Pickup locations
    for pl_data in PICKUP_LOCATIONS:
        pl = PickupLocation(**pl_data)
        db.add(pl)
        counts["pickup_locations"] += 1

    db.flush()  # ensure IDs are visible for FK references below

    # Riders
    for rider_data in RIDERS:
        rider = Rider(**rider_data)
        db.add(rider)
        log_rider_created(db, rider, actor=ActorType.SYSTEM)
        counts["riders"] += 1

    db.flush()

    # Orders
    for order_data in ORDERS:
        order = Order(**order_data)
        db.add(order)
        log_order_created(db, order, actor=ActorType.SYSTEM)
        counts["orders"] += 1

    db.flush()
    return {"skipped": False, **counts}
