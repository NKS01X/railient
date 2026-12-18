# Fog Mode

Fog Mode is a railway connection-risk and recovery system for passengers changing trains in India. It combines timetable information, running-status observations and probabilistic delay estimates to identify connections that may be missed and rank alternative services.

The core mathematical engine works without machine learning. An optional XGBoost quantile predictor supports offline experimentation with historical delay data.

## Current capabilities

| Component | Implementation | Status |
| --- | --- | --- |
| Railway data | Timetable cache, NTES transport, route lookup and fallback search | Live response validation pending |
| Risk engine | Delay distributions, transfer uncertainty and missed-connection probability | Replay prototype |
| Alert logic | Hysteresis, cancellation confirmation, recovery ranking and outbox contract | Domain logic present |
| AWS backend | Trip API, DynamoDB repositories, scheduled polling and SNS | Cloud-to-engine adapter integration pending |
| Machine learning | Historical data preparation, quantile training, evaluation and inference | [Evaluation-only weights](ml/README.md) cover October–December. Live mode defaults to math. |
| Infrastructure | Terraform, Lambda packaging and LocalStack | Deployment not verified |
| Web client | React/Vite dashboard | Not included yet |

## Architecture

```mermaid
flowchart TD
    A[Railway data / timetable] --> B[Provider and cache]
    C[Replay scenarios] --> D[Observation history]
    B -. integration .-> D
    D --> E[Mathematical predictor]
    D --> M[Optional quantile predictor]
    E --> R[Connection risk]
    M -. optional .-> R
    R --> S[Alert state machine]
    S --> F[Recovery ranking]
    S --> O[Alert outbox contract]
    API[Trip API Lambda] --> DB[(DynamoDB)]
    EB[EventBridge] --> W[Poller Lambda]
    W --> DB
    W -. adapter pending .-> R
    W --> SNS[SNS]
```

Missing observations are not treated as zero delay. Train-run identity, freshness and uncertainty are represented explicitly. Internal timestamps use UTC epoch seconds; delay and transfer durations are expressed in minutes.

## Repository layout

```text
backend/
  core/           Domain models, risk, transfer, state and timetable logic
  providers/      NTES, board parsing and replay
  timetable/      Schedule and timetable abstractions
  adapters/       Data-contract bridge
  predictors/     Shared features and quantile inference
  calibration/    Delay and connection evaluation
  db/             DynamoDB repositories
  handlers/       Trip API, polling and notifications
  jobs/           Timetable refresh and exception jobs
  cli.py          Offline replay CLI
ml/               Data preparation, training and evaluation
data/             Corridor seed, scenarios and generated demo ticks
infra/            Terraform resources
scripts/          Seeding, packaging and demonstrations
tests/            Domain, provider, backend and ML tests
docs/             Architecture and integration reference
compose.yaml      LocalStack configuration
```

## Getting started

From the repository root, using Python 3.12 for the backend:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m backend.cli all
python -m backend.cli run data/scenarios/demo_story.json --reasons
python -m pytest -q
python -m scripts.seed_dynamodb --dry-run
```

Replay runs on synthetic scenarios without AWS or live railway calls. The combined repository must still pass integration tests; the presence of source code does not establish live service readiness.

For optional training, use a separate environment compatible with the pinned packages in [ML requirements](ml/requirements.txt). Follow the [ML guide](ml/README.md).

## Documentation

- [Backend guide](backend/README.md)
- [Architecture](docs/architecture.md)
- [HTTP API contract](docs/api.md)
- [Integration boundaries](docs/integration.md)
- [Risk engine reference](docs/risk_engine.md)
- [ML pipeline](docs/ml_pipeline.md)
- [Terraform and LocalStack](infra/README.md)

## Deployment and limitations

The infrastructure defaults to a disabled poller and IAM-authenticated trip routes. Only the health endpoint is public. Per-user authorization and verified live railway integration remain outstanding. The risk estimates are experimental until calibrated on real delay and connection outcomes. Sample station walking times and generated replay observations are not measured field data.

Keep credentials, Terraform state, real passenger identifiers and raw sensitive logs outside Git. Review Terraform plans and confirm SNS subscriptions before enabling the poller.
