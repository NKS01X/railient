"""Durable notification queue in the trips table. Send at least once with a stable event ID."""

import logging
from botocore.exceptions import ClientError
from backend.db.trips_repo import conflict
from backend.db.serializer import decode

LOG = logging.getLogger(__name__)


def enqueue(trip, result, now):
    seq = trip["alert_seq"] + 1
    return dict(
        PK=f"NOTICE#{trip['id']}#{seq}",
        GSI1PK="OUTBOX",
        GSI1SK=now,
        created=now,
        attempts=0,
        sequence=seq,
        payload=result,
        trip={k: trip[k] for k in ("id", "interchange_code", "leg1_no", "leg2_no")},
    )


def may_notify(trip, test_owner):
    return test_owner is None or bool(test_owner and trip.get("owner") == test_owner)


def deliver(deps, item, now, notifier, *, test_owner=None):
    table = deps["trips"].table
    key = {"PK": item["PK"]}
    attempt = item["attempts"] + 1
    try:
        table.update_item(
            Key=key,
            UpdateExpression="SET GSI1SK=:lease, attempts=:next",
            ConditionExpression="GSI1PK=:q AND GSI1SK<=:now AND attempts=:old",
            ExpressionAttributeValues={
                ":lease": now + 180,
                ":q": "OUTBOX",
                ":now": now,
                ":old": attempt - 1,
                ":next": attempt,
            },
        )
    except ClientError as exc:
        if conflict(exc):
            return 0
        raise
    guard = dict(Key=key, ConditionExpression="attempts=:a", ExpressionAttributeValues={":a": attempt})
    current = deps["trips"].get(item["trip"]["id"])
    if (
        not current
        or not may_notify(current, test_owner)
        or current.get("last_notice") != item["PK"]
        or now - item["created"] > 3600
    ):
        table.delete_item(**guard)
        return 0
    try:
        notifier(deps["sns"], item["trip"], item["payload"], item["sequence"])
    except Exception:
        LOG.exception("Delivery failed for %s", item["PK"])
        guard["ExpressionAttributeValues"].update(
            {":due": now + min(900, 30 * 2**attempt), ":queue": "FAILED" if attempt >= 6 else "OUTBOX"}
        )
        table.update_item(**guard, UpdateExpression="SET GSI1PK=:queue,GSI1SK=:due")
        return 0
    kind = (item["payload"].get("alert") or {}).get("kind")
    if kind in ("CANCELLED", "CANCEL_REPORTED"):
        table.update_item(
            Key={"PK": current["PK"]},
            UpdateExpression="SET delivered_cancel=:id",
            ConditionExpression="last_notice=:id",
            ExpressionAttributeValues={":id": item["PK"]},
        )
    table.delete_item(**guard)
    return 1


def retry_pending(deps, now, notifier, *, test_owner=None):
    batch = deps["trips"].table.query(
        IndexName="GSI1",
        KeyConditionExpression="GSI1PK=:q AND GSI1SK<=:now",
        ExpressionAttributeValues={":q": "OUTBOX", ":now": now},
        Limit=25,
    )
    sent = 0
    for item in decode(batch["Items"]):
        try:
            sent += deliver(deps, item, now, notifier, test_owner=test_owner)
        except ClientError:
            LOG.exception("Could not process pending notification")
    return sent
