"""Alert outbox: an alert the engine decided to send must be DELIVERED, exactly
as decided, even if SNS fails or a Lambda crashes halfway.

DELIVERY GUARANTEE: at-least-once, NOT exactly-once. If a worker sends and
crashes before recording SENT, the lease expires and the alert is sent again
with the SAME key. Every message carries `key`; the app/web push consumer must
ignore keys it has already shown. (No ordinary SNS/SES workflow can do better.)

This module is the executable contract. Person 3's DynamoDB store must
implement OutboxStore with REAL conditional writes and pass the same tests
(tests/test_outbox_contract.py) against a local DynamoDB / LocalStack.

The rule that makes it work (Person 3):

  1. poller Lambda: ONE DynamoDB TransactWriteItems with
       - Trips: update state  IF alert_seq = :old        (no double decisions)
       - Outbox: put make_outbox_item(alert)  IF attribute_not_exists(key)
     Nothing is sent here. If this write fails, nothing was sent, and the next
     tick decides again: "sent but not saved" can't happen.
  2. notify Lambda (DynamoDB stream / SQS / every minute): for item in due():
       claim()  -> conditional update PENDING -> SENDING (with a lease)
       send via SNS/SES with item.key in the message (clients can de-duplicate)
       mark_sent() or mark_failed()  -> exponential back-off, then FAILED (alarm)
     A crash while SENDING: the lease expires and due() returns it again, so
     delivery is at-least-once: "saved but never sent" can't happen either.
  3. supersede(): a newer alert for the same trip makes stale, not-yet-sent
     risk notes pointless (don't send "at risk" after "likely to miss"), and a
     never-delivered "may be cancelled" + its retraction cancel each other out.
     Cancellation / missed alerts are never dropped otherwise.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Optional

from .models import Alert, _Serde

CRITICAL = {"CANCELLED", "CANCEL_REPORTED", "CANCEL_RETRACTED", "MISSED"}
BACKOFF_S = (30, 60, 120, 300, 600)
BACKOFF_URGENT_S = (10, 20, 40, 60, 120)
MAX_ATTEMPTS = 6
LEASE_S = 60
STALE_AFTER_S = 30 * 60          # non-critical alerts older than this are no longer worth sending


@dataclass
class OutboxItem(_Serde):
    key: str                      # = Alert.idempotency_key  ("<trip_id>#<alert_seq>")
    trip_id: str
    alert_seq: int
    kind: str
    urgency: str
    created_at: int
    payload: dict = field(default_factory=dict)   # Alert.to_dict()
    status: str = "PENDING"       # PENDING | SENDING | SENT | FAILED | SUPERSEDED | EXPIRED
    attempts: int = 0
    next_attempt_at: int = 0
    lease_until: Optional[int] = None
    last_error: Optional[str] = None
    sent_at: Optional[int] = None


def make_outbox_item(alert: Alert) -> OutboxItem:
    return OutboxItem(key=alert.idempotency_key, trip_id=alert.trip_id, alert_seq=alert.alert_seq,
                      kind=alert.kind.value, urgency=alert.urgency.value, created_at=alert.created_at,
                      payload=alert.to_dict(), next_attempt_at=alert.created_at)


def due(items: list, now: int) -> list:
    """Items to (re)try now: PENDING and due, or SENDING with an expired lease.
    Urgent first, then oldest."""
    out = [i for i in items
           if (i.status == "PENDING" and i.next_attempt_at <= now)
           or (i.status == "SENDING" and (i.lease_until or 0) <= now)]
    return sorted(out, key=lambda i: (i.urgency != "URGENT", i.created_at, i.alert_seq))


def claim(item: OutboxItem, now: int) -> OutboxItem:
    """PENDING -> SENDING. In DynamoDB: conditional update on the old status/lease."""
    i = copy.deepcopy(item)
    i.status, i.lease_until = "SENDING", now + LEASE_S
    i.attempts += 1
    return i


def mark_sent(item: OutboxItem, now: int) -> OutboxItem:
    i = copy.deepcopy(item)
    i.status, i.sent_at, i.lease_until, i.last_error = "SENT", now, None, None
    return i


def mark_failed(item: OutboxItem, now: int, error: str) -> OutboxItem:
    i = copy.deepcopy(item)
    i.last_error, i.lease_until = error, None
    if i.attempts >= MAX_ATTEMPTS:
        i.status = "FAILED"            # dead letter: raise a CloudWatch alarm
        return i
    sched = BACKOFF_URGENT_S if i.urgency == "URGENT" else BACKOFF_S
    i.status = "PENDING"
    i.next_attempt_at = now + sched[min(i.attempts - 1, len(sched) - 1)]
    return i


def supersede(items: list, new: OutboxItem) -> list:
    """Apply when enqueuing `new`. Returns the updated older items for the same trip."""
    out = []
    for i in items:
        if i.trip_id != new.trip_id or i.key == new.key or i.status != "PENDING" or i.alert_seq > new.alert_seq:
            out.append(i)
            continue
        j = copy.deepcopy(i)
        if new.kind == "CANCEL_RETRACTED" and i.kind in ("CANCEL_REPORTED", "CANCELLED"):
            j.status = "SUPERSEDED"
        elif i.kind not in CRITICAL:
            j.status = "SUPERSEDED"
        out.append(j)
    return out


def retraction_still_needed(items: list, retraction: OutboxItem) -> bool:
    """If the cancellation it corrects was never delivered, don't send the correction either."""
    return any(i.trip_id == retraction.trip_id and i.kind in ("CANCEL_REPORTED", "CANCELLED")
               and i.status == "SENT" for i in items)


def expire(items: list, now: int, closed_trips: set = frozenset()) -> list:
    """Drop non-critical alerts that are too old to help, or whose trip is closed."""
    out = []
    for i in items:
        j = i
        if i.status == "PENDING" and i.kind not in CRITICAL and (
                now - i.created_at > STALE_AFTER_S or i.trip_id in closed_trips):
            j = copy.deepcopy(i)
            j.status = "EXPIRED"
        out.append(j)
    return out


# ====================================================================== executable contract
from typing import Callable, Protocol


class OutboxStore(Protocol):
    def put_new(self, item: OutboxItem) -> bool:
        """Insert only if the key doesn't exist. DynamoDB: ConditionExpression
        'attribute_not_exists(#k)'. Normally part of the poller's TransactWriteItems."""
        ...

    def all_candidates(self, now: int) -> list:
        """Items that may be due (PENDING or SENDING). DynamoDB: query a GSI on status."""
        ...

    def items_for_trip(self, trip_id: str) -> list:
        """All outbox items of one trip, read with STRONG consistency.
        notify_decision() uses this to check whether a cancellation was really
        SENT before sending its retraction: an eventually-consistent read could
        miss a just-written SENT and wrongly skip (or wrongly send) a correction.
        DynamoDB: make trip_id the table's PARTITION key (sort key = alert_seq)
        and Query the base table with ConsistentRead=True. GSIs cannot be read
        strongly, so don't use a GSI for this call."""
        ...

    def compare_and_set(self, expected: OutboxItem, new: OutboxItem) -> bool:
        """Replace `expected` with `new` ONLY if the stored item still has the
        same status, lease_until and attempts as `expected`. DynamoDB:
          UpdateItem ... ConditionExpression
            '#s = :old_status AND attempts = :old_attempts AND
             (attribute_not_exists(lease_until) OR lease_until = :old_lease)'
        Returns False when another worker got there first."""
        ...


class InMemoryOutboxStore:
    """Reference store with true compare-and-set semantics (tests, local dev).
    Thread-safe: compare_and_set is atomic under a lock, like a DynamoDB
    conditional write."""

    def __init__(self):
        import threading
        self.items: dict = {}
        self._lock = threading.Lock()

    def put_new(self, item):
        with self._lock:
            if item.key in self.items:
                return False
            self.items[item.key] = copy.deepcopy(item)
            return True

    def all_candidates(self, now):
        return [copy.deepcopy(i) for i in self.items.values() if i.status in ("PENDING", "SENDING")]

    def items_for_trip(self, trip_id):
        return [copy.deepcopy(i) for i in self.items.values() if i.trip_id == trip_id]

    def compare_and_set(self, expected, new):
        with self._lock:
            cur = self.items.get(expected.key)
            if cur is None or (cur.status, cur.lease_until, cur.attempts) != (
                    expected.status, expected.lease_until, expected.attempts):
                return False
            self.items[expected.key] = copy.deepcopy(new)
            return True


def enqueue(store: OutboxStore, item: OutboxItem) -> bool:
    """Insert + supersede older pending items of the same trip (each via CAS)."""
    if not store.put_new(item):
        return False                      # duplicate enqueue (retried poller): harmless
    for old in store.items_for_trip(item.trip_id):
        if old.key == item.key:
            continue
        upd = supersede([old], item)[0]
        if upd.status != old.status:
            store.compare_and_set(old, upd)
    return True


def claim_atomic(store: OutboxStore, item: OutboxItem, now: int) -> Optional[OutboxItem]:
    """Claim for sending. Returns the claimed item, or None if another worker won."""
    claimed = claim(item, now)
    return claimed if store.compare_and_set(item, claimed) else None


def notify_decision(item: OutboxItem, trip_items: list, now: int, closed_trips=frozenset()) -> str:
    """SEND | SKIP_SUPERSEDED | SKIP_EXPIRED | SKIP_RETRACTION_UNNEEDED.
    Run AFTER claiming, right before sending."""
    if item.kind == "CANCEL_RETRACTED" and not retraction_still_needed(trip_items, item):
        return "SKIP_RETRACTION_UNNEEDED"   # the cancellation it corrects never reached the user
    if item.kind not in CRITICAL and (now - item.created_at > STALE_AFTER_S or item.trip_id in closed_trips):
        return "SKIP_EXPIRED"
    newer = [i for i in trip_items if i.alert_seq > item.alert_seq and i.status in ("PENDING", "SENDING", "SENT")]
    if item.kind not in CRITICAL and newer:
        return "SKIP_SUPERSEDED"
    return "SEND"


def run_worker_once(store: OutboxStore, send: Callable[[OutboxItem], None], now: int,
                    closed_trips=frozenset()) -> dict:
    """Reference notify worker. `send` raises on failure (SNS/SES error, timeout).
    Person 3's Lambda should do exactly this, with its DynamoDB store."""
    stats = {"sent": 0, "failed": 0, "skipped": 0, "lost_race": 0, "dead_letter": 0}
    for item in due(store.all_candidates(now), now):
        mine = claim_atomic(store, item, now)
        if mine is None:
            stats["lost_race"] += 1
            continue
        decision = notify_decision(mine, store.items_for_trip(mine.trip_id), now, closed_trips)
        if decision != "SEND":
            done = copy.deepcopy(mine)
            done.status = "EXPIRED" if decision == "SKIP_EXPIRED" else "SUPERSEDED"
            done.last_error, done.lease_until = decision, None
            store.compare_and_set(mine, done)
            stats["skipped"] += 1
            continue
        try:
            send(mine)
        except Exception as e:   # noqa: BLE001 - any delivery failure is retried
            nxt = mark_failed(mine, now, f"{type(e).__name__}: {e}")
            store.compare_and_set(mine, nxt)
            stats["dead_letter" if nxt.status == "FAILED" else "failed"] += 1
            continue
        store.compare_and_set(mine, mark_sent(mine, now))
        stats["sent"] += 1
    return stats


def dead_letters(items: list) -> list:
    """FAILED items: alarm on len() > 0 (CloudWatch). Recovery runbook in README."""
    return [i for i in items if i.status == "FAILED"]
