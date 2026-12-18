# Risk engine and replay — technical reference

This module is the risk engine, alert state machine, alternative-train ranking, timetable lookup logic and replay simulator. It's pure Python (standard library only), with no AWS, numpy or GPU. A tick with 6 alternative trains takes about 13 ms per trip.

```
python -m backend.cli                                       # all 10 scenarios + expectation checks (same as `all`)
python -m backend.cli run data/scenarios/demo_story.json --reasons
python -m backend.cli run data/scenarios/fog_creep.json --json mock.json   # mock API data for the frontend
pip install pytest && python -m pytest -q                   # 263 tests with requirements-ml installed (~16 s); ML tests skip without it
FOG_SLOW=1 python -m pytest -q -k fuzz                      # optional: fuzz at full 2,000-sample size (~30 s)
python -m backend.calibration delays boards.jsonl --fit     # score + fit delay forecasts on logged boards
python -m backend.calibration connections outcomes.jsonl    # Brier / reliability of P(miss) vs real outcomes
```

## Status: what this is and isn't yet

This is a **simulation-tested prototype**. It has never seen a real NTES response, a measured walking time or a real journey outcome. The workspace it was built in can't reach NTES. Every probability it shows is labelled *"Estimated chance (experimental model)"* until `config.calibration.status` is set to `CALIBRATED`, after the calibration below has been run on real data.

| Data | In this zip? |
|---|---|
| Real NTES responses | **No.** Synthetic fixtures only (`tests/fixtures/ntes/SYNTHETIC_*`), built from documented field names |
| Real timetables / delay history | **No** |
| Station walking times | **Sample only**, unverified |
| Replay scenarios / mock UI data | Yes (synthetic) |

### Prerequisites for real-data validation

1. **the railway-data layer:** run `scripts/capture_ntes_samples.py` once (a handful of polite calls). Then run `pytest tests/test_ntes_fixtures.py` and fix `PLATFORM_KEYS` / `ARRIVED_KEYS` to match the real field names. Try to capture:
   - a normal board
   - a fully cancelled train
   - a partly cancelled or short-terminated train
   - a short-originated train
   - a diverted train
   - a train that has arrived or departed (`live_status`)
   - one exceptions response for a cancelled date, to confirm `ExceptionDate` is the start date
2. **the backend integration layer:** log **every** board poll to S3 as JSONL (`StationBoard.to_dict()`), and log "Did you make it?" answers. That is the calibration data. A few days of the corridor is enough to start.
3. **Everyone:** measure platform-to-platform walking times at the demo stations. Fill `walk_matrix` (and `walk_matrix_step_free`), and only then set `verified: true`. Never set it just to hide the warning.

## v4.1: robustness patch (no architecture change)

| # | Finding | Fix | Regression tests |
|---|---|---|---|
| 1 | The 12-month requirement wasn't enforced | `ml/train.py` `check_months()` refuses to train unless **all 12 calendar months are in the TRAINING partition** (not merely in the source data). With the 70/15/15 chronological split that needs **about 17+ months of source runs**. | `test_training_refuses_partition_missing_months`; the fixture now trains on ~18 synthetic months |
| 2 | Validation runs could overlap the test period | `split()` purges validation runs still running at the test start, as training runs are purged at the validation start. **Both purges now use the calendar boundary (IST midnight)**; previously the training purge compared against the earliest validation run *end*, which let some overlapping runs through. Purge counts are stored in `metadata.split`. | `test_split_purges_overlapping_runs_on_both_boundaries` (overnight runs at both edges) |
| 3 | `QuantileDist` "exact" claim was too broad | Docstring now says the raw Q10/Q50/Q90 are reproduced exactly **only without `extra_sd` and `lo`**. Widening moves the effective Q10/Q90 outward (median kept); truncation moves the quantiles up and renormalises. `prediction["ml"]` reports the raw model quantiles; the engine uses the adjusted ones. | `test_raw_quantiles_exact_only_without_widening_or_truncation`, `test_distribution_stays_proper_after_widening_and_truncation` (monotone, normalised, ppf/cdf inverse), `test_engine_reports_raw_model_quantiles_and_uses_adjusted_ones` |
| 4 | Artifact validation was too thin | `validate_metadata()` checks: required fields, finite conformal widening ≥ 0, finite and ordered ranges on known numeric features, unique string vocab per categorical feature, valid `months_seen`. The model file must exist and be non-empty, and must load. The XGBoost **major** version must match, as must the feature count. Malformed → `NO_MODEL`; incompatible → `SCHEMA_MISMATCH`. **`load_predictor(dir)` returns `(None, reason)` instead of raising. Use it at Lambda init**, and the engine falls back to the mathematical projection with `fallback_reason="NO_MODEL"`. Training now clamps conformal widening at ≥ 0 (calibration may widen, never narrow) and records the raw value. | `test_malformed_artifacts_fail_safely` (9 cases), `test_missing_or_corrupt_model_file_falls_back` (missing / empty / corrupt → engine still works), `test_negative_conformal_score_never_narrows` |
| 5 | Reports from different runs could be mixed | `StopReport.service_date` (the run's origin date, the same identity as the dataset's `start_date`) is **required**. `ingest_stop_report` groups by run: duplicate and order checks within the run only; the last 4 reports per run, for the 3 most recent runs. That matters because **long-distance daily trains have two runs en route at once**, so history is never wiped when a new run appears. A report whose scheduled time can't belong to its run's days is rejected. The engine reads reports only through `reports_for_run(h, trip.travel_date)`, so `delay_slope` can never combine two runs. New fallbacks: `OTHER_RUN_ONLY`, `NO_SERVICE_DATE`. | `test_daily_train_runs_never_share_reports`, `test_trip_with_only_other_runs_reports_falls_back`, `test_overnight_run_keeps_its_reports_across_midnight` (same run across the date change), `test_overlapping_daily_runs_are_kept_apart`, `test_run_history_is_bounded_per_run` |

**For the backend integration layer:**
- Stored `StopReport`s now need `service_date`. Nothing has been deployed, so there's no migration.
- `stop_report_from_live_status(raw, schedule, start_date, now)` already fills it in.
- Key observation history by run too (StationState SK e.g. `TRAIN#<no>#<service_date>`).
- Load the model with `load_predictor()`.

**Still true:** every model result in this repo comes from **synthetic** data and shows the pipeline works, not real-world performance. Probabilities stay labelled experimental.

## v4: optional ML delay predictor + final integration fixes

**Nothing changes by default.** `config.prediction.mode = "mathematical"` runs exactly the v3.2 engine. The ML path is an *optional second predictor* behind an interface. `backend/` never imports XGBoost (a test enforces this), and every failure falls back to the mathematical projection with a recorded reason.

### How the pieces fit

```
OFFLINE (training environment with dataset access)
  dataset parquet --ml/prepare.py--> examples --ml/train.py--> ml/artifacts/{delay_quantiles.json, metadata.json}
                                                  ml/evaluate.py: ML vs persistence vs slope vs THE MATHEMATICAL ENGINE ENGINE
ONLINE (Lambda)
  NTES live_status "arrived at X" -> StopReport -> TrainHistory.stop_reports
  RiskEngine(predictor=QuantilePredictor("ml/artifacts")).leg1_projection(...)
     mode mathematical | shadow (record ML, decide with math) | hybrid (ML when valid, else math)
  -> the SAME leg-1 projection feeds P(miss), the timeline and the alternatives
```

| Piece | File | Notes |
|---|---|---|
| One feature definition for training **and** live | `backend/predictors/features.py` | Pure Python. Schema `fog-fq-1`. A parity test builds a historical row and a live row from the same stops and checks they're identical. |
| Interface + test stand-in | `backend/predictors/interface.py` | `DelayPredictor.predict(features) -> QuantileOutput`; `PredictorUnavailable(reason)`; `StaticPredictor` for tests and demos. |
| XGBoost adapter | `backend/predictors/quantile_predictor.py` | Lazy import; load once per Lambda. Refuses on: schema mismatch, unseen station or category (a new train number is OK), out-of-range horizon or delay, **months not seen in training**, non-finite output. Sorts crossed quantiles; applies the conformal widening. |
| Quantiles → distribution | `backend/predictors/quantile_dist.py` | Reproduces Q10/Q50/Q90 **exactly** and keeps skew (two half-normals around the median), instead of the PDF's single symmetric normal. Supports truncation; staleness widens it. Tails beyond Q10/Q90 are an assumption. |
| Live anchor | `models.StopReport`, `observations.ingest_stop_report`, `ntes_parse.stop_report_from_live_status` | Only a genuine "Train has arrived at X" counts (like `arrival_reported == True`). Never a board ETA or a predicted time. Validated: delay must equal actual − scheduled. |
| Modes and provenance | `config.prediction`, `RiskEvaluation.prediction` | `mode`, `used`, `model_version`, `feature_schema_version`, `fallback_reason` (NO_MODEL, NO_STOP_REPORT, NO_SCHEDULE, STALE_REPORT, NOT_UPSTREAM, AT_TARGET, UNSEEN_CATEGORY, OUT_OF_RANGE, SCHEMA_MISMATCH, MODEL_ERROR), plus both predictors' quantiles. |
| Training | `ml/prepare.py`, `ml/train.py`, `ml/evaluate.py`, `ml/make_synthetic.py` | See "Dataset rules" and "Rollout" below. |

### Dataset rules (Hugging Face `pjay-in/indian-railways-delays`)

- **Use the newer NTES config only** (`data/**`). `prepare.py` refuses files where `arrival_reported` is entirely null, which is the older Kaggle-converted config, unless you pass `--allow-unreported` on purpose.
- **Rows kept:** completed runs only (check the printed `status_values`; the exact strings aren't documented), no PEXP, only reported arrivals, −120 ≤ delay ≤ 720, and delay = actual − scheduled within 2 minutes.
- **Leakage guards:** features come only from the current and previous reported stop. The split is chronological by run date. Training runs that finish after the validation start are purged.
- **It is not a missed-connection dataset.** It trains and scores *delay forecasts*. P(miss) still needs real connection outcomes (`backend.calibration connections`).
- **Selection bias:** completed runs only. Cancellations and diversions are handled by the live cancellation logic, not by this model.

### Findings while building it (each is fixed or guarded, and tested)

1. **`remaining_stops` dropped from the schema.** The dataset counts every stop; the railway-data layer's corridor timetable omits non-corridor stops. The same trip would have a different value live than in training. `remaining_sched_min` carries the same signal identically.
2. **Unseen months.** `month` is numeric, so a month absent from training (a split ending in December, testing in January) is silently routed to another season's branch. On synthetic data this collapsed 80% coverage to 50%. The model refuses unseen months (math fallback), and since v4.1 **training refuses to run unless all 12 months are in the training partition** (about 17+ months of source data).
3. **pandas 3 timestamp units.** Timestamps are stored in microseconds, so `astype(int64) // 1e9` is 1,000× wrong. The conversion is now unit-independent, and a delay-consistency check catches this class of bug (it flagged 15,158 rows before the fix).
4. **Conformal calibration.** The validation period sets a widening of Q10/Q90 (stored in metadata, applied at inference), so the 80% band is calibrated by data rather than assumed.
5. **The PDF's symmetric normal discards skew.** The quantile distribution keeps it.

### Results so far (SYNTHETIC data, so these show the plumbing works, not how good the model is)

On a synthetic year in the dataset's schema: after calibration the 80% coverage was 0.785. ML median error was 4.3 min, versus 32.4 for the risk engine's engine and 32.2 for persistence. 8,270 rows from an unseen month were refused, and the gate recommended `hybrid`. **This says nothing about real trains.** The synthetic data has per-train drift that a two-point trend can't see. Only `ml/evaluate.py` on the real dataset can decide.

### Rollout (decision gate)

1. Train on the real newer config (≥ 12 months, including a winter): `python -m ml.prepare <parquets> --out ml/work/ex.parquet && python -m ml.train ml/work/ex.parquet --out ml/artifacts && python -m ml.evaluate ml/work/ex.parquet --artifacts ml/artifacts`
2. Deploy with `mode="shadow"`: ML is recorded in `evaluation.prediction`, and alerts don't change.
3. Switch to `mode="hybrid"` **only if** `evaluate.py` says so: ML beats **the risk engine's engine** on pinball loss, *and* 80% coverage is within 0.75–0.85 on held-out (ideally winter) data.
4. Probabilities stay labelled experimental until `backend.calibration connections` has scored real outcomes.

### Bridge fixes from the v3.2 review

| Item | Change |
|---|---|
| String delays crashed the bridge (`float("01:25")`) | `parse_delay_value`: numbers or the shared NTES parser ("01:25" → 85, "57:18" rejected, "On Time" → 0), with a warning. Each reading is converted inside a guard, so one bad reading never breaks a board. |
| Delay source | Timestamps (exp − sched) always win. `delay_min` is a fallback, used **only for the side it can be attributed to**. With both schedules listed it goes to arrival and departure stays unknown (`AMBIGUOUS_DELAY_SIDE`). With no schedule it's unusable (`DELAY_WITHOUT_SCHEDULE`). |
| Future `observed_at` | ≤ 120 s: clamped, with `FUTURE_OBSERVATION_CLAMPED`. Beyond that: rejected, with `FUTURE_OBSERVATION_TIME`. The core records clamps in the outcome detail. |
| Exception dates on overnight runs | Pass `station_date` (the interchange's calendar date). A cancellation is confirmed only if the start-date **and** station-date readings agree; otherwise "unknown" + a note, and the live board decides. Same rule in `ntes_parse`. |
| Station verification | `transfer.verify_station(profile, walk_matrix, method, measured_by, measured_on, n_walks)` is the **only** path to `verified`, and it records provenance. Estimates are refused. A `verified` flag without provenance is dropped when merging tiers, and a station-level estimate is never labelled "measured". |
| Integration test | the railway-data layer's `DelayReading` → bridge → history → risk → SAFE → AT_RISK transition with a RISK_ESCALATION alert. |
| Not fixable in the bridge | If the railway-data layer's parser has already turned "01:25" into `delay_min=1` *and* there are no exp/sched times, the information is lost. **the railway-data layer must use the shared parser.** |

### Integration responsibilities

**Railway data and NTES**
- Use `ntes_parse.parse_station_board` / `parse_delay_text` instead of the data layer's `_parse_delay_int` (fixes "00:05" → 0 and "01:25" → 1).
- Return `StationBoard` (`ok=False` on failure) instead of `[]`.
- Provide `StopReport`s via `ntes_parse.stop_report_from_live_status(client.live_status(no, date), schedule, start_date, now)`. Only "arrived at" messages count.
- Provide each leg-1 `TrainSchedule` (`bridge.schedule_from_train_meta`) to the poller.
- Rename the data layer's `FallbackOption` → `FallbackCandidate`, and stop importing the data layer's types from the risk engine's `models.py`.
- Run `scripts/capture_ntes_samples.py` for the seven cases.

**Infrastructure and ML operations**
- Download the newer config and run prepare/train/evaluate (≥ 12 months), with pinned `requirements-ml.txt`.
- Upload `ml/artifacts/` to S3 with its `model_version`.
- Lambda **container image** with xgboost. Construct `QuantilePredictor` once at module level, and pass `RiskEngine(cfg, stations, predictor=...)`.
- Set `PREDICTION_MODE` → `cfg.prediction.mode` (start with `shadow`).
- Store `TrainHistory.stop_reports` on StationState. Call `live_status` for leg-1 trains politely (about every 10–15 min while upstream of the interchange).
- Log `evaluation.prediction` (versions + `fallback_reason`) to S3/CloudWatch.
- Pass `leg1_schedule=` to `evaluate_tick`.
- Implement the outbox store (unchanged from v3.2).

**Frontend integration**
- Show `evaluation.prediction.used` as the forecast source ("historical-pattern model" vs "live-trend model").
- Show the median ETA and the 80% range (`leg1.p10/p50/p90`). Never call Q90 a guaranteed or latest arrival.
- Keep the experimental label.
- Never show `fallback_detail` (raw internals) to passengers.

**Everyone:** the mathematical engine stays the default and the fallback. The model is only switched on after the gate.

## v3.2: timetable and provider integration

The risk engine's `models.py`, `StationBoard`/`TrainObservation`, engine and state machine are **unchanged**. the railway-data layer's code plugs in through **one explicit boundary**, [the timetable bridge](../backend/adapters/person1_bridge.py). It's duck-typed, so it accepts the data layer's dataclasses or dicts and never imports the data layer's modules. Everything is tested on **the imported corridor data files** ([imported timetable fixtures](../tests/fixtures/person1/), copied unchanged).

| Provider output | Bridge function | Engine input |
|---|---|---|
| `list[DelayReading]` (ISO strings) | `board_from_delay_readings(readings, station, call_succeeded=None)` | `StationBoard` + `TrainObservation` (epoch s) |
| `FallbackOption` (`dep_at_src`, `train_type`, ...) | `fallbacks_from_candidates(cands)` | `FallbackOption` candidates → `rank_alternatives` |
| `ExceptionsResult` | `exception_check_from_result(res, start_date)` | `apply_exception_check(h, cancelled, t, note)` |
| `TrainMeta` (absolute minutes) | `schedule_from_train_meta(meta)` | `TrainSchedule` → `resolve_connection` |
| `StationTier` (typical/worst minutes) | `registry_with_tiers(default_registry(), tiers)` | `StationProfile` (station-level transfer estimate) |

Verified on the data layer's data:
- All 20 corridor trains convert with **exact** stop times (checked minute by minute against the data layer's absolute minutes).
- The data layer's weekday patterns are respected.
- Real connections resolve on the data layer's corridor.
- The data layer's station tiers drive the transfer estimate when platforms are unknown: typical → median, worst ≈ 95th percentile, minimum → floor.
- An end-to-end test runs the data layer's timetable and reading formats through the risk engine's engine.

Also new on the risk engine, with no structural change:
- train-type aliases (the data layer's `SF`, `VB`, `SHATABDI` map to the risk engine's codes, so reserved-only detection works)
- `TrainSchedule.weekdays`
- Unnao (ON) added to the corridor
- `NTESClientBoardProvider`: a live provider on the `ntes-client` transport, using the risk engine's shared parser
- outbox: a thread-safe reference store, real-thread claim races (exactly one winner, 25 trials × 8 threads), and a strongly-consistent `items_for_trip` requirement (query the base table with `ConsistentRead=True`, never a GSI)

### Railway-data compatibility findings

| # | Finding | Evidence | Suggested fix |
|---|---|---|---|
| 1 | **Delay parser misreads NTES's `HH:MM`** | The data layer's `_parse_delay_int`: `"00:05"` → 0, `"01:25"` → 1, `"57:18"` → 57 (junk accepted). Every delay under an hour becomes "on time". | Use the risk engine's shared `ntes_parse.parse_delay_text` (also handles "On Time" and junk > 12 h). |
| 2 | **Board times dated with the fetch date** | A train due 00:30 seen at 23:50 is dated 24 h early. | Pick the day nearest the fetch time (as `ntes_parse.parse_board_time` does). The bridge repairs it meanwhile (`DATE_REPAIRED` warning). |
| 3 | **`[]` for both "failed" and "empty"** | `get_station_board` returns `[]` on robots block, HTTP error, bad JSON and an empty board. | Return the risk engine's `StationBoard(ok=False/True)`. Until then the bridge treats `[]` as a failed poll. |
| 4 | **Live endpoint and schema unverified** | It calls `mntes/q?opt=StationBoard` and expects `trains`/`train_no`/`delay_min`. RailPull and `ntes-client` (both known to work) use `crisns/AppServAnd` → `TrainsAtStation`/`TrainNumber`/`DelayArr`. | Use `ntes-client.station_live()` + the risk engine's parser (`NTESClientBoardProvider`). Keep the data layer's rate limit, retries and caching around it. |
| 5 | **No cancellation flags, one delay for arrival and departure** | `DelayReading` has neither. | Board cancellations come through the risk engine's parser; until then the bridge marks cancel flags as unknown (`NO_CANCELLATION_INFO`). |
| 6 | **Name collision** | The data layer's `types.py` tries to import `FallbackOption` etc. from the risk engine's `models.py`. The risk engine has a different `FallbackOption`, so if the import ever partly succeeds, the data layer's code breaks. | Import the data layer's timetable types only from the timetable type module. Rename the data layer's to `FallbackCandidate`. Convert through the bridge. |
| 7 | **Replay factory** | `factory.get_provider("replay")` expects a `ReplayDelayProvider` with the data layer's interface. | For `DATA_MODE=replay`, use the risk engine's `ReplayProvider` (it returns `StationBoard`). |
| 8 | **Transfer estimates disagree** | The data layer's NDLS typical is 25 min; the risk engine's formula with known platforms gives ~10–12. Both are unverified estimates. | Measure the demo stations. Until then we use the data layer's station estimate for unknown platforms, and the data layer's minimum as a floor. |
| 9 | **Access policy** | A robots.txt check and a rate limit are not permission. | Confirm the hackathon allows live NTES access; keep replay as the demo path. |

Keep as is: the data layer's timetable repo and service, the fallback finder's run-date, overnight and exception filtering, the corridor seed and tiers, and the nightly/weekly jobs.

**Wording, until the railway-data layer captures real responses:** the parser is *prepared for NTES integration, not verified against live NTES*. P(miss) stays labelled experimental in the UI (passing tests ≠ calibrated: a predicted 70% isn't yet shown to mean 70% of real misses).

## v3.1: input robustness (no new models, on purpose)

The next gains come from data quality and empirical validation, not more prediction machinery. So v3.1 only hardens inputs, delivery and tests:

| Fix | Detail |
|---|---|
| Unexpected board = failed poll | A missing or `null` `TrainsAtStation`, or any non-list shape (e.g. `{"message": "Service temporarily unavailable"}`), is now `ok=False`. Only an explicit `[]` is a successful empty board. |
| Cancel flags are tri-state | `cancelled` / `arr_cancelled` / `dep_cancelled` are `True` / `False` / `None`. Absent or unreadable is **unknown**, never "running". Unreadable values raise a structured warning. |
| Structured warnings | `board.warnings` entries are `{code, train_no, field, value}`. Codes: `UNREADABLE_DELAY`, `JUNK_DELAY`, `UNREADABLE_CANCEL_FLAG`, `UNREADABLE_STATUS_FLAG`, `UNREADABLE_SCHEDULE`, `MISSING_TRAIN_NUMBER`, `BAD_ENTRY`. `warning_counts(board)` gives the CloudWatch counters. |
| Leap day | `"29-Feb"` dates are parsed by trying every candidate year (previously it gave up at the first invalid one). |
| Audit trail | A CORRECTED reading (same timestamp, new values) keeps the old and new values in `TrainHistory.corrections` (last 20). |
| Old readings | A reading up to 36 h old is kept but marked STALE, instead of being rejected at 12 h (long-distance trains can go hours between updates). |
| Outbox | An executable contract: an `OutboxStore` protocol with compare-and-set, `enqueue`, `claim_atomic`, `notify_decision` (wires in `retraction_still_needed`) and a reference `run_worker_once`. `tests/test_outbox_contract.py` proves: only one of two racing workers claims; only one wins an expired-lease re-claim; delivery is at-least-once with the same key; failures go to retry, then dead letter; an undelivered cancel is never "corrected". |
| Tests | Full suite ~10 s (was ~40 s, and timed out on a slower machine). Fuzz uses 200 samples by default; `FOG_SLOW=1` runs production size. Calibration replays only each run's time window (a real performance fix for days of logs). |

**Still not verified** (needs the railway-data layer's real captures; don't mark as verified until then):
- the platform field name
- the exact arrival/departure status fields
- what the general `Cancel` flag covers
- whether `ExceptionDate` is the operating (start) date

## What's new in v3

| Area | Change |
|---|---|
| NTES parsing | "On Time" was read as *unknown*; it's now 0. ETA/ETD are parsed and used when the delay text is missing. Arrived/departed come from `isArrived`/`isDeparted` if present, and from the new `parse_live_status()` (CurrentStation + LastUpdate) otherwise. Unreadable values become `board.warnings`, never crashes. A capture script and fixture tests are included. |
| Ingest | Every poll records an explicit `ObservationOutcome`: FOUND, DUPLICATE, CORRECTED, OUT_OF_ORDER, NOT_LISTED, AMBIGUOUS_RUN, POLL_FAILED, WRONG_STATION or INVALID, with counters. Each reading gets a stable `observation_id`. Milliseconds-vs-seconds, clock skew and impossibly old readings are rejected (`check_epoch_seconds`). **Retimed trains:** NTES delays are re-based onto the trip's stored schedule. |
| Calibration | `backend/calibration`: delay-forecast scoring from logged boards (80% coverage, PIT, pinball loss, by horizon and data trust), a parameter grid search, and Brier/reliability scoring of P(miss) from real outcomes. Verified to recover a known truth on synthetic data. Probabilities are labelled experimental. |
| Transfer | Measured step-free routes (`walk_matrix_step_free`) for wheelchair and elderly users. Temporary station overrides (`set_override`) for a lift out of service or crowding. Notes appear in the reasons. |
| Alternatives | `plan` (your original train) is now **separate** from `alternatives` (replacements). Boarding is labelled as an estimate ("seat availability NOT checked"). Each option has `why` and `dest_code`. |
| Explanations | `TickResult.headline` combines risk **and** data confidence (e.g. "Connection currently looks safe, but live updates are old"). New reasons: delay change ("Its delay grew by 12 min in the last 30 min"), retimed train, diversion note, station notes. `evaluation.timeline` gives the epochs for a connection-timeline chart. |
| Alert delivery | `core/outbox.py`: transactional outbox. Commit the state and alert together, send afterwards, with lease, retry/back-off, dead letter, supersede and expiry. An undelivered "may be cancelled" and its retraction cancel each other out. |
| Idempotency | `trip_fingerprint()` gives a deterministic trip id (creating the same trip twice is harmless). Two Lambdas on the same tick produce identical decisions; the `alert_seq` conditional write lets only one win. |
| Tests | `tests/test_edge_matrix.py` maps all 53 checklist items to a test, or identifies the remaining integration dependency. |

## What's new in v2

| Area | Change |
|---|---|
| Corridor | NDLS–ALJN–CNB–LKO–BSB (`data/corridor.json`). PRYJ is listed as a candidate: many Delhi–Varanasi trains run via Prayagraj, so confirm with your demo trains. |
| Cancellations | One cancel flag is now **reported**, not final, and the trip stays open. It's **confirmed** by a 2nd board reading or by the NTES `exceptions()` list. If leg 2 leaves within 45 minutes, we send an URGENT warning clearly marked unconfirmed. If the train shows up running, we send **one correction**. A cancelled trip is closed only after the connection time has passed. |
| Wrong-day runs | `ingest(..., expected_sched=...)` picks the run of the train whose scheduled time matches the trip. Yesterday's late-running copy of the same number is ignored. |
| Alternatives | Live status comes from the same station board. Ranking is by expected arrival, including falling back if you miss it. Wait time, night-time waiting and reserved-only trains are penalised. Your plan is listed first. The list is recomputed every tick and attached to alerts. |
| Timetable | Read-through cache logic (`backend/timetable/`): corridor pre-loaded, other trains fetched from NTES on demand. Includes a negative cache, stale fallback, version stamps, connection resolution (midnight and multi-day safe), the nightly refresh plan and the cap on off-corridor polling. |
| NTES parsing | `backend/providers/ntes_parse.py`: the station board parser and the exceptions parser. It handles the "No Exceptional Details" error, "Y"/"N" flags and junk delays. |
| Walking time | The reason list now tells users when a station's walking time is estimated rather than measured. Unknown stations get a wider uncertainty. |

## Pipeline (one tick, one trip)

```
station board poll ─ingest(expected_sched)─► TrainHistory: leg 1, leg 2, each alternative
   (+ exceptions() check when a cancel flag first appears)
                                    │
  cancel_state ── DataTrust ── delay projection ── transfer time      [observations, propagation, transfer]
                                    │
  Monte Carlo: P(miss), spare-time interval, reasons                  [risk_engine]
                                    │
  rank alternatives on the SAME Monte Carlo draws                     [alternatives]
                                    │
  status + "is an alert worth sending now?"                           [state_machine]
                                    ▼
      TickResult { evaluation, state, alert | None, alternatives }
```

## The maths

**Connection.** `slack = scheduled_buffer + D2 − D1 − T`, and you miss the train if `slack < 0`. D1 is leg 1's arrival delay, D2 is leg 2's departure delay and T is the transfer time. P(miss) comes from 2,000 Latin-hypercube samples seeded by `trip_id`. Using the same draws every tick means P(miss) only changes when the data changes. The tests check it against the analytic Gaussian formula, and it agrees within 1.2 percentage points.

**Leg 1.**
- A Theil–Sen line through the last ≤6 readings.
- The trend counts only with ≥4 readings over ≥20 minutes, shrunk by its significance: `v·v²/(v²+se²)`. It's capped to [−0.25, +0.75].
- A jump in the dangerous direction is believed immediately. A drop needs confirmation.
- Damped-trend fixed point to the moment of arrival.
- Uncertainty is `σ² = obs² + q·H + (k·blind)² + resid²`.
- Right-skewed split-normal, truncated by facts. "Not arrived at time t" is used only if NTES explicitly said so.

**Leg 2.** It's handled cautiously, because its lateness helps the passenger:
- With no data, it's assumed on time.
- The trend is never extrapolated upward, and the level never goes above the latest report.
- An upward jump needs confirmation.
- Its delay credit decays as data ages.
- The spread is symmetric and clamped at the earliest possible departure.

**Transfer.** `LogNormal(median=(walk + coach + boarding) × mobility × crowd)`. If a platform is unknown, the walk is the upper quartile of all pairs. An unknown station gets a wider spread.

**Alternatives** (`core/alternatives.py`).
- Each train's chance of being caught uses **the same leg 1 and walking-pace samples** as the main check, so "missed this one, missed the next too" is correctly correlated.
- If you miss the train you aimed for, you take the later catchable train that **arrives first**, not merely the next departure.
- Score (lower is better): `E[arrival with fall-back] + wait_weight·E[wait] + 0.5·night-wait + 45 if reserved-only + risk_weight·P(miss)·60`.
- Only **feasible** trains are recommended (P(catch) ≥ 70%; 85% for the "safest" goal). They're ordered by score: the soonest train you can realistically catch without a long wait first, then feasible trains with longer waits.
- Trains you probably can't catch appear last, as LONG_SHOT. A train 6 or 24 hours later can never beat a feasible sooner one.
- Goals: `balanced`, `earliest`, `least_waiting`, `safest` (`Trip.alt_goal`).
- Each option shows: P(catch), live status ("running 15 min late, updated 3 min ago"), expected departure and arrival, wait time, boarding type (unreserved coaches or reserved seats only) and "if missed: X".

## Statuses and alerts

| Status | Meaning |
|---|---|
| SAFE / AT_RISK / LIKELY_MISS | Risk bands with hysteresis (balanced: enter at 15% and 60%, leave below 10% and 48%). Thresholds turn cautious when no feasible alternative exists. |
| CANCEL_REPORTED | One source says a leg is cancelled; not yet confirmed. Alert held unless departure is close. |
| CANCELLED | Confirmed. One alert, with alternatives if leg 2 was cancelled. Still monitored so we can retract it. |
| MISSED / CONNECTED | Leg 2 has left (or the connection time has passed). |

Alert kinds:
- `RISK_ESCALATION`, `RISK_RECOVERY`, `STALE_DATA`
- `CANCEL_REPORTED`, `CANCELLED`, `CANCEL_RETRACTED`, `MISSED`

Other rules:
- At most one alert per tick, and `alert_seq` goes up by exactly 1 per alert. Use it for the conditional write.
- An all-clear is never sent while risk is rising again.
- A stale note is folded into a pending warning.
- Quiet hours hold non-urgent alerts.
- A correction is never held back.

## Contracts

**Everyone.** `backend/core/models.py` is the contract. Times are UTC epoch **seconds**, delays are **minutes**, and positive delay means late.

**Railway data, NTES and fallback search.**
- Parse boards with `parse_station_board(client.station_live(code, 4), code, fetched_at)`. Print one real response and fix `PLATFORM_KEYS`; the platform field name is unverified.
- Exceptions: call `client.exceptions(no)`. On `NTESError`, pass `error_message=str(e)` to `parse_exceptions`. "No Exceptional Details" means no exceptions, not a failure.
- **Verify that NTES `ExceptionDate` is the train's start date**, using one cancelled train.
- Build schedules with `TrainSchedule.from_railpull(record)`. Implement `ScheduleFetcher` (`fetch_schedule`, `trains_between`) with a ~10 s timeout. Raise `TrainNotFound` vs `FetchFailed` correctly.
- FallbackFinder must return `FallbackOption`s with **`type_code`** and **`sched_arr_dest`** (needed for ranking). Filter run dates, parcel trains (PEXP), and leg 1 and leg 2 themselves.
- Station profiles: measure walking times at ALJN, CNB and LKO, fill `walk_matrix` and set `verified: true`.

**Lambda and DynamoDB integration.**

```python
from backend.core.observations import ingest, apply_exception_check, LEG1, LEG2
from backend.core.risk_engine import RiskEngine
from backend.core.state_machine import AlertStateMachine, evaluate_tick
from backend.core.transfer import default_registry
from backend.providers.ntes_parse import parse_exceptions
ENGINE = RiskEngine(stations=default_registry()); MACHINE = AlertStateMachine(ENGINE.cfg)

board = provider.station_board(trip.interchange, now)                 # ONE poll per interchange
h1 = ingest(h1, board, LEG1, expected_sched=trip.leg1_sched_arr)
h2 = ingest(h2, board, LEG2, expected_sched=trip.leg2_sched_dep)
alt_h = {o.train_no: ingest(alt_h[o.train_no], board, LEG2, expected_sched=o.sched_dep) for o in options}
if h2.cancel_streak == 1 and h2.exception_checked_at is None:          # first cancel flag: confirm it
    rep = parse_exceptions(trip.leg2_train, now, ...)                  # one NTES call
    h2 = apply_exception_check(h2, rep.cancelled_on(trip.leg2_start_date), now)
res = evaluate_tick(ENGINE, MACHINE, trip, h1, h2, state, now, options=options, alt_histories=alt_h)
# ONE transaction: state IF alert_seq = :old  +  outbox put make_outbox_item(res.alert) (if any)
# GET /trips/{id} returns res.to_dict() (headline, plan, alternatives, evaluation.timeline, ...)
```

- **`POST /trips`:**
  - `TimetableService(store, fetcher).get_train(no, now)` for both legs. `LookupUnavailable` means "couldn't verify this train, try again".
  - Then `resolve_connection(leg1, leg2, date)` (raises `ConnectionError_` with a user-facing message), then `trip.validate()` and `ENGINE.design_check(trip)`.
  - Fill `leg2_start_date` and `leg2_sched_arr_dest`.
  - Call `exceptions()` once for both legs on the travel date.
- **Nightly:** `plan_refresh(...)`, which runs `exceptions()` for corridor trains plus trains in active trips, and full schedules weekly. Write with the version condition, and never wipe the table.
- **Every sweep:** `choose_poll_stations(active, corridor, cap)`. While `over_cap` isn't empty, refuse new off-corridor trips.
- **Alerts (at-least-once, NOT exactly-once):**
  - Never call SNS from the poller. Use one `TransactWriteItems`: the Trips conditional update plus an Outbox put of `make_outbox_item(res.alert)` with `attribute_not_exists(key)`.
  - The notify Lambda is `run_worker_once()`, with a DynamoDB `OutboxStore`. Its `compare_and_set` must be a conditional `UpdateItem` on status, attempts and lease_until (the exact expression is in `core/outbox.py`).
  - **Pass `tests/test_outbox_contract.py` against LocalStack before calling delivery reliable.** Until then it's a tested design, not a production implementation.
  - Every message carries `key`; the app and web-push consumer must ignore keys it has already shown, because a crash between send and mark can resend.
  - **Dead letters:** alarm when `dead_letters()` isn't empty. Runbook: check SNS/SES limits and the endpoint; if the trip is still active, reset the item to PENDING with attempts=0; otherwise mark it EXPIRED and note it in the incident log.
- **Trip ids:** use `trip_fingerprint(...)` with `attribute_not_exists(trip_id)`.
- **Logging:** write every `StationBoard.to_dict()` to S3 (calibration data) and watch `TrainHistory.outcome_counts` in CloudWatch (e.g. a spike in AMBIGUOUS_RUN or INVALID means a parsing or contract bug).
- DynamoDB: use `to_dynamo()` / `from_dynamo()`, because floats are rejected.
- `/demo/tick`: `ReplayProvider` (`to_state()` / `from_state()`), with knobs `drop_pings`, `add_delay` and `set_platform`.

**Frontend integration.** Show `TickResult.to_dict()` (see `data/mock/*.json`).
- **Top line:** `headline`.
- **Badge:** `state.status`, plus a STALE chip if `evaluation.data_trust == "STALE"`.
- **"Unconfirmed" banner** for `CANCEL_REPORTED`.
- **Probability:** label it with `evaluation.p_miss_label` ("experimental model" until calibrated).
- **Timeline chart:** `evaluation.timeline`.
- **Your plan vs replacements:** show `plan` and `alternatives[]` (`tier`, `note`, `why`, `p_catch`, `boarding`) as two separate sections. Never show a seat as available; the boarding text is an estimate.
- **"Why" list:** `evaluation.reasons`.

## Real vs assumed

- **Real:**
  - NTES field names and RailPull's lessons (2/4/8 h board windows, junk delays over 12 h, the `Day` semantics, PEXP, station renames)
  - ntes-client's behaviour on "No Exceptional Details"
- **Unverified (check against one real response):**
  - the platform field name on the board
  - whether NTES `ExceptionDate` is the start date
  - what the general `Cancel` flag covers
- **Assumed (calibrate):**
  - every number in `core/config.py`: delay diffusion, blind penalty, transfer tiers and mobility factors, alternative score weights, the reserved-only train list
- **Calibrating it:**
  - **Delay forecasts** can be calibrated from logged boards alone, with no passengers needed: `python -m backend.calibration delays boards.jsonl --fit`. Aim for 80% coverage ≈ 0.80 and a flat PIT histogram, then paste `config_snippet` into the config.
  - **The final P(miss)** also depends on real transfer times, so it needs real outcomes: `python -m backend.calibration connections outcomes.jsonl` (Brier skill > 0, reliability bins on the diagonal).
  - Only then set `calibration.status = "CALIBRATED"`.
- **Scenarios** use placeholder train numbers (99xxx) on real corridor stations. Swap in real schedules from the railway-data layer.