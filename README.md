# Fog Mode

Fog Mode helps passengers taking two Indian Railways services detect a connection at risk before the interchange and find a later service. It combines a cached timetable, live running information, a probabilistic risk engine, and a notification pipeline. The project is being developed in four independent tracks.

## Current implementation

This repository contains Person 1's original data and fallback source files and Person 3's backend and infrastructure. Python bytecode from the original ZIP is deliberately excluded; it is generated locally and was compiled for a different Python runtime. Person 2's risk engine and replay scenarios, Person 4's frontend, and the optional ML predictor are **not** included. No live prediction, AWS deployment, or reliable live NTES integration is claimed yet.

| Track | Scope | Status in this repository |
| --- | --- | --- |
| Data and fallback | NTES provider, timetable cache, seed data, fallback ranking | Imported from original archive; live verification pending |
| Risk and replay | Probability, state machine, replay | Integration interface only |
| AWS backend | DynamoDB, REST API, poller, SNS, Terraform | Implemented; offline unit tests run |
| Frontend | React/Vite trip dashboard | Not included |
| Optional ML | Historical delay projection and uncertainty | Not included |

## Architecture

```mermaid
flowchart LR
    UI[React client / signed CLI] --> GW[HTTP API Gateway]
    GW --> API[Trip API Lambda]
    API --> D[(DynamoDB)]
    EB[EventBridge every 5 min] --> P[Poller Lambda]
    P --> D
    P --> N[NTES or Replay provider]
    P --> R[Risk adapter: Person 2]
    R --> F[Fallback finder]
    P --> S[SNS email and HTTPS]
```

The API validates both services, resolves the interchange, derives origin service dates, computes absolute IST timestamps, and stores the trip in a sparse active-trip index. The worker queries that index (no Trips table scan), groups imminent trips by interchange, and persists only newer observations. Far-away trips use targeted status polling at most every 30 minutes. An evaluated risk payload is written conditionally before notification. Missing risk code causes no fabricated alerts.

## Layout

```text
backend/core/        Person 1 timetable, shared-type adapter, fallback search
backend/providers/   NTES provider and provider factory
backend/jobs/        Person 1 refresh utilities
backend/db/          DynamoDB repositories and Decimal conversion
backend/handlers/    Trip API, validation, poller, SNS, integration boundaries
scripts/             Seed data, demonstrations, Lambda packaging
infra/               Terraform only (no SAM template)
data/                Small curated offline timetable and station tiers
tests/               Backend unit tests
compose.yaml         LocalStack development environment
docs/                API and integration contracts
```

## Local tests

Use Python 3.12, Docker (for packaging and LocalStack), Terraform >= 1.5 and an AWS CLI configured for the appropriate environment.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt pytest
python -m pytest -q
python -m scripts.seed_dynamodb --dry-run
```

The unit tests use mocked tables and providers, not live railway or AWS calls. See [backend guide](backend/README.md), [API contract](docs/api.md), [integration contract](docs/integration.md), and [Terraform and LocalStack guide](infra/README.md).

## Deployment safety

Infrastructure defaults to poller disabled and IAM-authenticated trip routes. Only `/health` is public. Keep the project private and use a dedicated demo account. The current API assumes a trusted team/demo principal; per-user access and authorization are not implemented. Do not expose production passenger data through it. Do not store AWS credentials, Terraform state, or private contact information in Git. SNS recipients must confirm subscriptions, and a shared topic broadcasts all alerts to its subscribers.
