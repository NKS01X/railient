# Backend integration

## Monitoring

The worker groups trips within eight hours of arrival by interchange. It fetches one NTES board per station and uses targeted runs for missing trains and upstream ML reports. More distant trips use targeted checks at most every 30 minutes. The worker shares run and exception requests within a cycle. The scheduled entry point returns immediately in replay mode.

The timetable adapter caches validated schedules for six hours. A failed refresh can use the last successful schedule. A published list of origin run dates takes precedence over a weekly match. The worker matches trains against the scheduled interchange time and checks the origin date on targeted calls. A confirmed earlier arrival can anchor ML. An ETA alone cannot.

`risk_adapter.evaluate` restores monitor state and train histories, ingests observations and exception signals, and calls `evaluate_tick`. Failed polls let existing readings age. On warnings the worker looks up departures within 24 hours of projected transfer readiness and ranks them with live board observations where available. Only the final evaluation advances the stored state. `domain_status` preserves the full engine status when the API groups warning levels.

## Delivery

The conditional trip update and notification insert share a transaction. The worker leases due OUTBOX records for three minutes and retries failed sends with backoff. Six failures move an item to FAILED. Superseded notices and notices older than an hour are discarded. Stopping a trip clears its pending notice. A cancellation correction requires a recorded successful cancellation publish.

Delivery is at least once. Consumers should deduplicate by `event_id`. A successful publish confirms acceptance by the messaging service. It cannot confirm receipt by a passenger. The existing topic is shared. Keep real notifications disabled until recipient isolation, permissions and delivery have been verified.

## Verification

Install the backend and development requirements plus the ML dependencies described in the [ML guide](../ml/README.md). Run from the repository root.

```sh
OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 python -m pytest -q
python -m backend.cli all
python -m scripts.seed_dynamodb --dry-run
```

The integration suite uses Moto tables and a simulated notifier. It covers owner isolation, replay, schedule refresh, cancellation and restoration, retries and collection of passenger outcomes. Recorded observations can be evaluated locally with these commands.

```sh
python -m backend.calibration delays boards.jsonl
python -m backend.calibration connections outcomes.jsonl
```

Set `FOG_BOARD_LOG` to a private writable JSONL path to append station boards. Logging defaults off. Use one outcome response per trip in the second file. Trips without a forecast at least 30 minutes before departure are excluded from scoring.

## Outstanding field checks

Live samples included a normal schedule, station board, train search, run status and empty exception result. Partial cancellations, diversions and overnight exception dates still need verified live examples. Station walking times require local measurement. Real passenger responses are needed to calibrate connection risk. Deployment, identity provider setup and messaging remain separate operational work.
