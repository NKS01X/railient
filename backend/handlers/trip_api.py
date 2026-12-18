"""HTTP API v2 entry point. Risk and replay remain separately owned modules."""

import time
import base64
import json
import logging
import os
from .runtime import dependencies
from .trip_service import build_trip, InvalidTrip
from backend.db.cache_repo import CacheUnavailable

LOG = logging.getLogger(__name__)


def response(code, payload=None):
    return {
        "statusCode": code,
        "headers": {"content-type": "application/json"},
        "body": json.dumps(payload) if payload is not None else "",
    }


def public_trip(trip):
    return {
        k: v
        for k, v in trip.items()
        if k
        not in ("PK", "GSI1PK", "GSI1SK", "owner", "monitor", "histories", "last_notice", "delivered_cancel")
    }


def search(deps, q):
    mode = os.getenv("DATA_MODE", "ntes")

    def fetch():
        if mode != "ntes":
            return [t.to_dict() for t in deps["seed"].list_trains() if q in t.train_no or q in t.name.upper()]
        from ntes import NTESClient

        raw = NTESClient(timeout=8, retries=1).search(q)
        if not isinstance(raw, dict) or not isinstance(raw.get("Trains"), list):
            raise CacheUnavailable("malformed search results")
        return [
            dict(
                train_no=str(t["TrainNumber"]),
                name=t.get("TrainName", ""),
                train_type=t.get("Type", ""),
                src_code=t.get("Source"),
                dst_code=t.get("Destination"),
            )
            for t in raw["Trains"]
            if isinstance(t, dict) and t.get("TrainNumber")
        ]

    value, status = deps["cache"].read_through(f"SEARCH#v2#{mode}#{q}", "RESULTS", 86400, fetch)
    return {"results": value, "cache_status": status}


def handler(event, context=None):
    try:
        method = event.get("requestContext", {}).get("http", {}).get("method", event.get("httpMethod", ""))
        path = event.get("rawPath", event.get("path", "")).rstrip("/") or "/"
        if method == "GET" and path == "/health":
            return response(
                200,
                {"status": "ok", "data_mode": os.getenv("DATA_MODE", "ntes"), "scope": "process liveness"},
            )
        from .identity import owner_of

        owner = owner_of(event)
        if not owner:
            return response(401, {"error": "authenticated identity required"})
        deps = dependencies()
        raw = event.get("body") or "{}"
        if event.get("isBase64Encoded"):
            raw = base64.b64decode(raw).decode()
        body = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(body, dict):
            raise InvalidTrip("request body must be a JSON object")
        trips = deps["trips"]
        if method == "GET" and path == "/meta/trains":
            q = (event.get("queryStringParameters") or {}).get("q", "").strip().upper()
            if not 3 <= len(q) <= 80:
                raise InvalidTrip("q must have 3–80 characters")
            return response(200, search(deps, q))
        if path == "/trips":
            if method == "POST":
                return response(
                    201, public_trip(trips.create(dict(build_trip(deps["timetable"], body), owner=owner)))
                )
            if method == "GET":
                return response(
                    200, {"trips": [public_trip(t) for t in trips.active() if t.get("owner") == owner]}
                )
        if (
            method == "POST"
            and path.startswith("/trips/")
            and path.endswith("/outcome")
            and path.count("/") == 3
        ):
            trip = trips.get(path.split("/")[2])
            if not trip or trip.get("owner") != owner:
                return response(404, {"error": "trip not found"})
            if type(body.get("missed")) is not bool:
                raise InvalidTrip("missed must be a boolean")
            now = int(time.time())
            if now < trip["sched_dep_2_epoch"]:
                return response(409, {"error": "scheduled departure is still ahead"})
            answer = trips.record_outcome(trip, body["missed"], now)
            return response(200, answer) if answer else response(409, {"error": "outcome already recorded"})
        if path.startswith("/trips/") and path.count("/") == 2:
            ident = path.split("/")[-1]
            trip = trips.get(ident)
            if not trip or trip.get("owner") != owner:
                return response(404, {"error": "trip not found"})
            if method == "GET":
                return response(200, public_trip(trip))
            if method == "DELETE":
                return (
                    response(204) if trips.deactivate(ident) else response(404, {"error": "trip not found"})
                )
        if method == "POST" and path == "/demo/tick":
            if os.getenv("DATA_MODE") != "replay" or os.getenv("ENABLE_DEMO_TICK", "").lower() != "true":
                return response(404, {"error": "demo disabled"})
            # Demo uses a separate invocation only when explicitly enabled.
            from .demo import demo_tick

            return response(200, demo_tick(body, deps, owner))
        return response(404, {"error": "route not found"})
    except (InvalidTrip, ValueError, TypeError) as exc:
        return response(400, {"error": str(exc)})
    except CacheUnavailable:
        return response(503, {"error": "train metadata unavailable"})
    except NotImplementedError as exc:
        return response(501, {"error": str(exc)})
    except Exception:
        LOG.exception("API failure")
        return response(500, {"error": "internal service error"})
