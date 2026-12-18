# Backend

The backend separates the dependency-light risk engine from railway data access, storage and AWS runtime handlers.

## Data access

- `TripsRepo` stores one trip per `TRIP#<uuid>` partition key. `GSI1PK=ACTIVE` and numeric `GSI1SK` index active trips by scheduled interchange arrival. Deactivation removes both GSI keys. Evaluation updates require the current sequence and active flag, and increment the sequence so another worker cannot overwrite a stale evaluation.
- `CacheRepo` reads explicit expiration timestamps, returns `hit`, `miss_live`, or `stale_fallback`, and refuses to replace valid historical data on upstream failure. DynamoDB's asynchronous TTL is not an application freshness guarantee.
- `StateRepo` stores station poll metadata and six distinct observations per train **and origin run date**. It does not replace a previous observation on failure or a duplicate timestamp.
- `serializer.py` recursively converts finite floating point values to Decimal for boto3, then back for JSON responses.

### Timetable and storage contracts

The timetable repository and seed script use `TRAIN#<no>/META`, `STATION#<code>/TIER`, and `SRC#DST/<time>#<train>` plus route metadata/locks. Keep that existing key layout; do not seed a second incompatible PairIndex. `SEARCH#<query>/RESULTS` is added by the backend. Station observation keys are `STN#<code>/TRN#<train>#<origin_date>` to prevent a previous day's delayed service from contaminating a new trip. Far-out observations use `TRN#<train>/RUN#<origin_date>`.

Train creation currently uses stored the railway-data layer metadata or the curated JSON fallback. On-demand full-train schedule ingestion and strict run-date parsing for unknown trains still need the verified NTES response adapter; unknown services are rejected rather than guessed. Seed the DynamoDB timetable before testing fallback search. the railway-data layer's route service provides lazy pair lookups. The current provider reports one delay value, not distinct arrival and departure delays; the integration passes the actual raw observation and does not manufacture either value.

## Polling and alerts

The scheduled worker is limited to one concurrent invocation. It groups near trips by station and asks for one 2, 4, or 8 hour board; a missing/stale train is queried individually with a per-sweep deduplication cache. Far trips use targeted observations and exception checks. Board errors and empty boards are treated as ambiguous, not as cancellations. The risk adapter receives observation errors and the previous reliable observations. Once the cloud-to-engine adapter is wired it can return states and a projected arrival; the worker then calls the existing fallback finder where applicable.

Risk transitions persist before notification. Notification messages use SNS protocol-specific JSON with a readable email body. Same-state re-alerts and durable SNS retry/outbox handling are not implemented; a publish failure is logged after the state write and requires recovery. The the risk engine state machine owns hysteresis and cancellation/miss decisions. Fallback candidates still require full live delay overlays and exact 24-hour filtering for final spec compliance.

`/demo/tick` is deliberately disabled unless both replay mode and the explicit flag are set. The replay controls must be connected to the HTTP runtime. Live API and replay tick concurrency should be checked during integration.

## Offline engine

Run `python -m backend.cli all` from the root to exercise deterministic scenarios. The domain risk engine, observation history, transfer estimates, state machine and replay logic are documented in [the technical reference](../docs/risk_engine.md). The AWS runtime still requires an explicit adapter and replay factory integration.
