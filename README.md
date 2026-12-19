<p align="center">
  <img src="docs/assets/railient.webp" alt="Railient honey badger mascot" width="220" />
</p>

# Railient

Railient helps passengers changing trains in India answer two questions. Will I have time to reach the next platform? If I miss my train, what can I take instead?

[Open Railient](https://railient.vercel.app/) · [Run the demo](web/README.md) · [API reference](docs/api.md)

Railient combines train schedules, running updates and estimated walking time to show how many minutes you may have to spare. It estimates the chance of missing a connection and ranks alternative trains.

The core mathematical engine works without machine learning. An optional XGBoost quantile predictor supports seasonal inference and offline evaluation.

## Current capabilities

| Component | Implementation | Status |
| --- | --- | --- |
| Railway data | Timetable cache, NTES transport, route lookup and fallback search | Normal NTES samples checked, disruption coverage partial |
| Risk engine | Delay distributions, transfer uncertainty and missed-connection probability | Integrated with replay and polling |
| Alert logic | Hysteresis, cancellation confirmation, recovery ranking and outbox contract | Transactional queue tested locally |
| AWS backend | Trip API, DynamoDB repositories, scheduled polling and SNS | Tested with simulated storage and notifications |
| Machine learning | Historical data preparation, quantile training, evaluation and inference | [Opt-in seasonal weights](ml/README.md) cover October–December. Live mode defaults to math. |
| Infrastructure | Terraform, Lambda packaging and LocalStack | Deployment not verified |
| Web client | React/Vite dashboard | Demo and authenticated API modes |

## Architecture

```mermaid
flowchart TD
    A[Railway data / timetable] --> B[Provider and cache]
    C[Replay scenarios] --> D[Observation history]
    B --> D
    D --> E[Mathematical predictor]
    D --> M[Optional quantile predictor]
    E --> R[Connection risk]
    M -. optional .-> R
    R --> S[Alert state machine]
    S --> F[Recovery ranking]
    S --> O[Alert outbox contract]
    UI[Railient web app] --> API[Trip API Lambda]
    API --> DB[(DynamoDB)]
    EB[EventBridge] --> W[Poller Lambda]
    W --> DB
    W --> D
    O --> SNS[SNS]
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
web/              React dashboard and Vercel config
tests/            Domain, provider, backend and ML tests
docs/             Architecture and integration reference
compose.yaml      LocalStack configuration
```

## Getting started

### Try the web app

With Node.js 24 and npm installed, run the following commands.

```bash
git clone https://github.com/NKS01X/railient.git
cd railient/web
npm ci
npm run dev
```

Open [localhost:5173](http://localhost:5173). Local development uses sample trips by default. Choose **Demo mode** to simulate delays without AWS credentials.

### Run the backend offline

From the repository root, use Python 3.12.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m backend.cli all
python -m backend.cli run data/scenarios/demo_story.json --reasons
python -m pytest -q
python -m scripts.seed_dynamodb --dry-run
```

Replay runs on synthetic scenarios without AWS or live railway calls. The integration tests use isolated storage and simulated delivery.

For optional training, use a separate environment compatible with the pinned packages in [ML requirements](ml/requirements.txt). Follow the [ML guide](ml/README.md).

## Documentation

- [Web setup and demo](web/README.md)
- [Backend guide](backend/README.md)
- [Architecture](docs/architecture.md)
- [HTTP API contract](docs/api.md)
- [Integration boundaries](docs/integration.md)
- [Risk engine reference](docs/risk_engine.md)
- [ML pipeline](docs/ml_pipeline.md)
- [Terraform and LocalStack](infra/README.md)

## Deploy the backend

With Python 3.12, pip, Terraform 1.7+ and a recent AWS CLI v2 installed, run from the repository root.

```bash
aws login --region ap-south-1
python3.12 -m scripts.deploy plan
python3.12 -m scripts.deploy
```

Review the account and Terraform plan before confirming billable resources. The command builds the API and ML layers, applies Terraform, seeds missing data and checks the endpoint. Use `python3.12 -m scripts.deploy build` for a local build without AWS. See the [deployment guide](infra/README.md) for profiles, state and polling.

## Deployment and limitations

The infrastructure defaults to a disabled poller and IAM-authenticated trip routes. Only the health endpoint is public. The backend enforces ownership. Live authentication and delivery still require deployment checks. The risk estimates are experimental until calibrated on real delay and connection outcomes. Sample station walking times and generated replay observations are not measured field data.

Keep credentials, Terraform state, real passenger identifiers and raw sensitive logs outside Git. Review Terraform plans and confirm SNS subscriptions before enabling the poller.
