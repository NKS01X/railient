# Backend

The backend separates the dependency-light risk engine from railway data access, storage and AWS runtime handlers.

## Data access

- `TripsRepo` stores one trip per `TRIP#<uuid>` partition key. `GSI1PK=ACTIVE` and numeric `GSI1SK` index active trips by scheduled interchange arrival. Deactivation removes both GSI keys. Evaluation updates require the current sequence and active flag, and increment the sequence so another worker cannot overwrite a stale evaluation.
- `CacheRepo` reads explicit expiration timestamps, returns `hit`, `miss_live`, or `stale_fallback`, and refuses to replace valid historical data on upstream failure. DynamoDB's asynchronous TTL is not an application freshness guarantee.
- `StateRepo` stores station poll metadata and six distinct observations per train **and origin run date**. It does not replace a previous observation on failure or a duplicate timestamp.
- `serializer.py` recursively converts finite floating point values to Decimal for boto3, then back for JSON responses.

### Timetable and storage contracts

The timetable repository and seed script use `TRAIN#<no>/META`, `STATION#<code>/TIER`, and `SRC#DST/<time>#<train>` plus route metadata/locks. Keep that existing key layout; do not seed a second incompatible PairIndex. `SEARCH#<query>/RESULTS` is added by the backend. Station observation keys are `STN#<code>/TRN#<train>#<origin_date>` to prevent a previous day's delayed service from contaminating a new trip. Far-out observations use `TRN#<train>/RUN#<origin_date>`.

Trip creation checks `TRAIN#<no>/SCHEDULE` in live mode. If its stops fail validation, the API retries that leg against `TRAIN#<no>/META` and checks the stored operating days. See [trip validation](../docs/api.md#how-the-api-validates-a-trip) for the separate missing-schedule path. Live monitoring stores typed histories on each trip alongside the engine state. The legacy delay adapter also supports station-level history.

## Monitoring and replay

See [backend integration](../docs/integration.md) for request grouping, live observations, retry behavior and calibration. See the [API contract](../docs/api.md) for authentication and replay actions. The [ML guide](../ml/README.md) explains seasonal opt-in.

Run `python -m backend.cli all` from the repository root to exercise deterministic scenarios without network access.
