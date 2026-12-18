# Infrastructure — Terraform

This directory is the only infrastructure-as-code implementation. It provisions three on-demand DynamoDB tables, sparse active-trip GSI, timetable TTL, two Python 3.12 Lambda functions, scoped IAM roles, HTTP API Gateway, a disabled-by-default EventBridge schedule, CloudWatch log groups and optional SNS email/HTTPS subscriptions.

## Package and validate

From repository root:

```bash
./scripts/build_lambda.sh
cd infra
terraform init
terraform fmt -check -recursive
terraform validate
terraform plan
```

The packaging script builds Linux x86_64 dependencies inside an AWS-compatible Python 3.12 container. Terraform does not build Python packages itself; rebuild the ZIP before each code deployment. The default memory is 256 MB; measure cold starts and raise it if needed. The schedule interval is five minutes and worker concurrency is one. Long sweeps can hit the 180-second timeout; bound active trips and measure production traffic before scale-out.

## LocalStack

Docker Compose starts a loopback-only LocalStack endpoint. The Docker socket mount is required by LocalStack for Lambda containers; use a trusted isolated dev host. Install `terraform-local` and AWS CLI separately. LocalStack edition/version support varies; IAM, API Gateway v2, SNS and EventBridge behavior are not guaranteed to match AWS. This local configuration has not been executed here.

```bash
docker compose up -d
./scripts/build_lambda.sh
export AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test AWS_DEFAULT_REGION=ap-south-1
cd infra
tflocal init
tflocal apply -var='enable_poller=false'
cd ..
python -m scripts.seed_dynamodb --local --endpoint-url http://localhost:4566 \
  --timetable-table fog-mode-timetable --station-state-table fog-mode-station-state
```

Use separate working directories/state for LocalStack and AWS. Do not reuse dummy credentials in a live environment. When running the Python handlers directly outside Lambda, set `AWS_ENDPOINT_URL=http://localhost:4566` and all three table environment variables. When running inside LocalStack Lambda, use the injected endpoint or a container-reachable LocalStack address, not host loopback.

## AWS deployment (manual, not executed)

Use a separate AWS account/profile with budget alerts. `terraform apply` creates billable resources; inspect the plan first. Copy the example variables if needed, set an explicit CORS origin and keep the schedule disabled until the seed and integration checks pass.

```bash
cd infra
terraform init
terraform plan -out fog.tfplan
terraform apply fog.tfplan
terraform output
cd ..
python -m scripts.seed_dynamodb --region ap-south-1 \
  --timetable-table fog-mode-timetable --station-state-table fog-mode-station-state
```

Check `/health`, then send IAM-signed requests to trip endpoints. The API is not a public user-facing service yet. SNS `alert_email` and `webhook_url` are optional; confirm subscriptions and verify messages before enabling poller (`enable_poller=true`). Use `data_mode=replay` and `enable_demo_tick=true` only after the replay factory and HTTP controls have been integrated. Use the same Terraform state to destroy demo resources when no longer needed (`terraform destroy` after reviewing the plan). State files may contain sensitive metadata and must not be committed.

## Verification status

Terraform and Docker binaries were not available in the authoring runtime, so `terraform validate`, packaging, LocalStack and AWS deployment have not been run. Python unit tests use fakes only. No AWS resources were created by this work.