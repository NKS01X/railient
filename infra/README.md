# Deploy the Fog Mode backend

Install Python 3.12 with pip, Terraform 1.7+ and a recent AWS CLI v2 with `aws login` support. Use an account that can manage the resources below, pass the Lambda execution roles and seed DynamoDB. From the repository root run these commands.

```bash
aws login --region ap-south-1
python3.12 -m scripts.deploy
```

On Windows use `py -3.12` in place of `python3.12`. For an existing IAM Identity Center profile use `aws sso login --profile fog` and run the second command with `AWS_PROFILE=fog`. Use the same account, region, checkout and Terraform state for subsequent updates.

The deploy command builds all three ZIPs, initializes Terraform and validates the configuration. It uses AWS CLI credentials in memory and prints the caller ARN. Verify the account and review Terraform's plan before typing `yes`. Applying creates billable resources. After apply the command inserts missing seed records, retries the public health check and prints the API URL. Rerunning after a failed seed or delayed API startup preserves existing records. A health response checks process liveness only.

The default region is Mumbai (`ap-south-1`). Terraform state lives under `infra/` and may contain sensitive data. Back it up securely and keep it out of Git. For shared deployments configure a locking remote backend first.

## Optional commands

| Command from repository root | Purpose |
| --- | --- |
| `python3.12 -m scripts.deploy build` | Build Linux x86_64 wheels into ZIPs and validate Terraform without AWS login |
| `python3.12 -m scripts.deploy plan` | Build, validate and preview changes in the logged-in account |
| `python3.12 -m scripts.check_package` | Smoke-test extracted packages on Linux x86_64 after building |
| `terraform -chdir=infra test` | Check default and replay plans against a mocked provider after building |
| `terraform -chdir=infra output` | Show deployed endpoint, region, tables and SNS topic |

## Defaults and operations

Terraform provisions three on-demand DynamoDB tables, an HTTP API, two Python 3.12 Lambdas, IAM roles, log groups, an SNS topic and a disabled EventBridge schedule. Only `GET /health` is public. Use SigV4 with individual IAM identities and `execute-api:Invoke` permission for trip routes. A browser bearer token alone cannot pass this gateway.

The poller gets two layers containing NumPy, SciPy, CPU XGBoost and the original compressed seasonal model. The API stays at 256 MiB, and seasonal polling uses at least 4096 MiB for model loading. Hybrid inference uses ML for eligible October–December arrivals and mathematical fallback otherwise. Set `prediction_mode = "mathematical"` to omit the layers or `"shadow"` to compare predictions. Both alternatives still build the ZIPs locally.

No configuration file is required. For overrides copy `infra/terraform.tfvars.example` to `infra/terraform.tfvars` and rerun the deploy command. Check the seed, authenticated requests and live NTES response before setting `enable_poller = true`. Polls run every five minutes in NTES mode with a 180-second timeout. Accounts with sufficient quota can set `poller_reserved_concurrency = 1` to prevent overlapping invocations. For isolated demos set `data_mode = "replay"` and `enable_demo_tick = true`.

Subscriptions are empty by default. The topic is shared across trips. Keep real passenger alerts off until recipient isolation is available. For a private test endpoint use `alert_email` or `webhook_url` and confirm the subscription.

The build downloads pinned binary wheels using pip. Docker is optional for AWS deployment. The build checks the 50 MiB per-upload and 250 MiB combined extracted limits. After dependency changes update `infra/requirements-lambda.txt` and rerun the package smoke test. Do not commit the generated archives.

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

## Browser access

For the React app, configure an existing OpenID Connect provider to issue access tokens for this API. Set its issuer URL, API audience, and required access-token scope in `terraform.tfvars`:

```hcl
web_jwt = {
  issuer   = "https://issuer.example.com"
  audience = "fog-mode"
  scope    = "fog:trips"
}
cors_origins = ["http://localhost:5173", "https://fog.example.com"]
```

Replace the examples with your actual provider values and web origins. Applying this configuration changes the protected routes from IAM authorization to JWT authorization and preserves the public health check. Keep `web_jwt` unset for SigV4 clients. Trip ownership is tied to the authenticated principal, so existing IAM-owned trips remain separate from JWT-owned trips.

Set the frontend's `VITE_API_BASE_URL` to the deployed API URL and connect through Settings with an access token scoped to that API. See [the web setup](../web/README.md).
