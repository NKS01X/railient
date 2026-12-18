"""Trip persistence, sparse active index and optimistic concurrency."""

from uuid import uuid4
from botocore.exceptions import ClientError
from .serializer import encode, decode


def conflict(exc):
    return exc.response["Error"]["Code"] == "ConditionalCheckFailedException"


class TripsRepo:
    def __init__(self, table):
        self.table = table

    def create(self, fields):
        ident = str(uuid4())
        item = {
            **fields,
            "PK": f"TRIP#{ident}",
            "id": ident,
            "GSI1PK": "ACTIVE",
            "GSI1SK": fields["sched_arr_1_epoch"],
            "active_flag": True,
            "alert_state": "SAFE",
            "alert_seq": 0,
            "consecutive_risk_ticks": 0,
            "consecutive_safe_ticks": 0,
            "alert_history": [],
            "last_risk_payload": None,
        }
        self.table.put_item(Item=encode(item), ConditionExpression="attribute_not_exists(PK)")
        return item

    def get(self, ident):
        return decode(self.table.get_item(Key={"PK": f"TRIP#{ident}"}, ConsistentRead=True).get("Item"))

    def active(self):
        args = dict(
            IndexName="GSI1",
            KeyConditionExpression="GSI1PK = :active",
            ExpressionAttributeValues={":active": "ACTIVE"},
        )
        while True:
            result = self.table.query(**args)
            yield from decode(result.get("Items", []))
            if not result.get("LastEvaluatedKey"):
                break
            args["ExclusiveStartKey"] = result["LastEvaluatedKey"]

    def deactivate(self, ident):
        try:
            self.table.update_item(
                Key={"PK": f"TRIP#{ident}"},
                UpdateExpression="SET active_flag = :false REMOVE GSI1PK, GSI1SK, last_notice",
                ConditionExpression="attribute_exists(PK)",
                ExpressionAttributeValues={":false": False},
            )
            return True
        except ClientError as exc:
            if conflict(exc) or any(
                r.get("Code") == "ConditionalCheckFailed" for r in exc.response.get("CancellationReasons", [])
            ):
                return False
            raise

    def record_outcome(self, trip, missed, now):
        """One passenger answer per trip. Freeze the pre-departure forecast with it."""
        outcome = dict(trip.get("forecast", {}), trip_id=trip["id"], missed=missed, answered_at=now)
        try:
            self.table.update_item(
                Key={"PK": trip["PK"]},
                UpdateExpression="SET outcome = :answer",
                ConditionExpression="#owner = :owner AND attribute_not_exists(outcome)",
                ExpressionAttributeNames={"#owner": "owner"},
                ExpressionAttributeValues={":owner": trip["owner"], ":answer": encode(outcome)},
            )
            return outcome
        except ClientError as exc:
            if not conflict(exc):
                raise
            saved = (self.get(trip["id"]) or {}).get("outcome", {})
            return saved if saved.get("missed") is missed else None

    def save_evaluation(self, trip, fields, terminal=False, notice=None):
        """Increment sequence for every evaluation to prevent stale tick overwrites."""
        fields = {**fields, "alert_seq": trip["alert_seq"] + 1}
        if notice:
            fields["last_notice"] = notice["PK"]
        if terminal:
            fields["active_flag"] = False
        names = {f"#f{i}": k for i, k in enumerate(fields)}
        values = {f":v{i}": encode(v) for i, v in enumerate(fields.values())}
        values.update({":expected": trip["alert_seq"], ":active": True})
        expression = "SET " + ", ".join(f"#f{i} = :v{i}" for i in range(len(fields)))
        if terminal:
            expression += " REMOVE GSI1PK, GSI1SK"
        try:
            update = dict(
                Key={"PK": trip["PK"]},
                UpdateExpression=expression,
                ConditionExpression="alert_seq = :expected AND active_flag = :active",
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=values,
            )
            if notice:
                name = self.table.name
                self.table.meta.client.transact_write_items(
                    TransactItems=[
                        {"Update": dict(TableName=name, **update)},
                        {
                            "Put": dict(
                                TableName=name,
                                Item=encode(notice),
                                ConditionExpression="attribute_not_exists(PK)",
                            )
                        },
                    ]
                )
            else:
                self.table.update_item(**update)
            return True
        except ClientError as exc:
            if conflict(exc) or any(
                r.get("Code") == "ConditionalCheckFailed" for r in exc.response.get("CancellationReasons", [])
            ):
                return False
            raise
