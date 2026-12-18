# HTTP API contract

The HTTP API uses API Gateway payload version 2.0. Except `/health`, Terraform requires AWS IAM / SigV4 authentication. A browser frontend needs a trusted backend proxy or a properly scoped temporary-credential authentication flow; never embed a long-lived AWS key in Vite.

| Method | Path | Response |
| --- | --- | --- |
| GET | `/health` | 200 process liveness and data mode (not upstream health) |
| GET | `/meta/trains?q=120` | 200 results and cache status, 400 invalid prefix, 503 unavailable |
| POST | `/trips` | 201 created trip, 400 invalid trip |
| GET | `/trips` | 200 active trip list |
| GET | `/trips/{id}` | 200 trip with last risk payload and history, 404 missing |
| DELETE | `/trips/{id}` | 204 deactivated, 404 missing |
| POST | `/demo/tick` | 200 replay evaluation, 404 disabled, 501 missing integration |

Example request (seed fixture, not a verified live schedule):

```json
{
  "date": "2026-12-18",
  "leg1": {"train_no": "12560", "src_code": "NDLS", "dst_code": "CNB"},
  "leg2": {"train_no": "13238", "src_code": "CNB", "dst_code": "BSB", "date": "2026-12-19"},
  "transfer_pref": "family"
}
```

`date` is the first boarding date in Asia/Kolkata. `leg2.date` is optional; if omitted the API tries the interchange arrival date, then the following day when necessary. The connection must depart no earlier than scheduled first arrival and within 24 hours. Origin dates are computed from the zero-based day offsets in the railway-data layer's seed. The API verifies route stop order, passenger train type and available run flags.

The stored trip exposes `id`, `leg1_no`, `leg2_no`, `interchange_code`, `leg1_start_date`, `leg2_start_date`, `sched_arr_1_epoch`, `sched_dep_2_epoch`, `leg2_sched_arr_epoch`, `transfer_pref`, `alert_state`, `alert_seq`, `last_risk_payload`, and `alert_history`. Epochs are UTC seconds derived from IST times. Until evaluation is available, `last_risk_payload` is null: initial `SAFE` is a state machine default, not verified safety. UI must show pending evaluation, not 0% risk.

Replay actions: `advance`, `drop_pings`, `change_platform`, `delay_leg2`, `cancel_leg2`, `reset`. Their parameter details will be locked with the risk engine. Raw search response normalization and frontend hydration remain integration items.