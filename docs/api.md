# HTTP API contract

The HTTP API uses API Gateway payload version 2.0. Except `/health`, Terraform requires AWS IAM / SigV4 authentication. When Cognito or an external JWT issuer is configured, protected routes require a scoped access token. Never embed AWS keys in Vite.

| Method | Path | Response |
| --- | --- | --- |
| GET | `/health` | 200 process liveness and data mode (not upstream health) |
| GET | `/meta/trains?q=120` | 200 results and cache status, 400 invalid prefix, 503 unavailable |
| POST | `/trips` | 201 created trip, 400 invalid trip |
| GET | `/trips` | 200 active trip list |
| GET | `/trips/{id}` | 200 trip with last risk payload and history, 404 missing |
| DELETE | `/trips/{id}` | 204 deactivated, 404 missing |
| POST | `/trips/{id}/outcome` | 200 saved answer, 409 premature or conflicting answer |
| POST | `/demo/tick` | 200 replay evaluation, 404 disabled, 400 invalid action |

Example request (seed fixture, not a verified live schedule):

```json
{
  "date": "2026-12-18",
  "leg1": {"train_no": "12560", "src_code": "NDLS", "dst_code": "CNB"},
  "leg2": {"train_no": "13238", "src_code": "CNB", "dst_code": "BSB", "date": "2026-12-19"},
  "transfer_pref": "family"
}
```

`date` is the first boarding date in Asia/Kolkata. `leg2.date` is optional; if omitted the API tries the interchange arrival date, then the following day when necessary. The connection must depart strictly after scheduled first arrival and within 24 hours. Origin dates are computed from the zero-based day offsets in the timetable selected for each leg. The API verifies route stop order, passenger train type and available run flags.

The stored trip exposes `id`, `leg1_no`, `leg2_no`, `interchange_code`, `leg1_start_date`, `leg2_start_date`, `sched_arr_1_epoch`, `sched_dep_2_epoch`, `leg2_sched_arr_epoch`, `transfer_pref`, `alert_state`, `alert_seq`, `last_risk_payload`, and `alert_history`. Epochs are UTC seconds derived from IST times. Until evaluation is available, `last_risk_payload` is null: initial `SAFE` is a state machine default, not verified safety. UI must show pending evaluation, not 0% risk.

## How the API validates a trip

The API checks each leg independently. The boarding station must have one departure and the destination must have one arrival. The departure stop must come first in the stop sequence.

| Schedule available | Validation source |
| --- | --- |
| NTES schedule with valid stops | Live schedule and applicable calendar checks |
| NTES schedule with missing, ambiguous or reversed stops | DynamoDB `TRAIN#<number>` / `META` record, including its operating days and stored exceptions |
| No NTES schedule, or replay mode | DynamoDB metadata first, then the bundled seed if metadata is absent |

A valid live route that does not run on the requested date still fails validation. Parcel trains and inconsistent overnight times also fail. The stop-order retry does not override those checks.

### Troubleshooting `invalid stop order`

For a `400` response, use the train number in the error to identify the affected leg. Check the station codes, direction, stop sequence and arrival or departure fields. If the live stops fail, the API needs a valid stored metadata record for that leg. The bundled seed alone cannot rescue a conflicting live schedule.

For an existing AWS deployment, verify that the [trip API Lambda](../backend/handlers/trip_service.py) includes the fallback change. See the [backend deployment guide](../infra/README.md) before applying changes.

## Authentication

Except for health checks, requests without a verified identity receive 401. Trusted gateway JWT issuer and subject or an IAM user ARN identify the caller. Only pass gateway-generated request context to this handler. Never share an IAM principal across passengers. Other users’ trips and legacy ownerless records return 404.

For direct bearer verification configure `FOG_OIDC_ISSUER`, `FOG_OIDC_AUDIENCE` and the PEM public signing key in `FOG_OIDC_PUBLIC_KEY`. Use RS256 access tokens with an API-specific audience, subject and expiration. Rotate the pinned public key with the issuer. The handler cannot change gateway admission rules.

## Outcomes and replay

After scheduled departure the trip owner can post `{"missed":true}` or `{"missed":false}`. The response includes the last forecast made at least 30 minutes before departure if one was available. Repeating the same answer returns the stored record.

Set `DATA_MODE=replay` and `ENABLE_DEMO_TICK=true` to enable replay. Send an action and optional scenario name (default `demo_story`). Each caller has an independent clock for each scenario. Use `reset`, `advance` with 1–100 steps, `drop_pings` with `n` from 1–100, `change_platform` with a platform string, `delay_leg2` with 1–720 minutes, or `cancel_leg2`. Platform and ping actions accept `role` of `leg1` or `leg2`. Reset after the scenario ends.
