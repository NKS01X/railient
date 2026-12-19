# Deploy the Railient backend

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

Terraform provisions three on-demand DynamoDB tables, an HTTP API, two Python 3.12 Lambdas, IAM roles, log groups, an SNS topic and a disabled EventBridge schedule. Only `GET /health` is public. Use SigV4 with individual IAM identities and `execute-api:Invoke` permission for trip routes. Cognito or an external JWT issuer can be configured for browser access as described below.

The poller gets two layers containing NumPy, SciPy, CPU XGBoost and the original compressed seasonal model. The API stays at 256 MiB, and seasonal polling uses at least 4096 MiB for model loading. Hybrid inference uses ML for eligible October–December arrivals and mathematical fallback otherwise. Set `prediction_mode = "mathematical"` to omit the layers or `"shadow"` to compare predictions. Both alternatives still build the ZIPs locally.

No configuration file is required. For overrides copy `infra/terraform.tfvars.example` to `infra/terraform.tfvars` and rerun the deploy command. Check the seed, authenticated requests and live NTES response before setting `enable_poller = true`. Polls run every five minutes in NTES mode with a 180-second timeout. Accounts with sufficient quota can set `poller_reserved_concurrency = 1` to prevent overlapping invocations. For isolated demos set `data_mode = "replay"` and `enable_demo_tick = true`.

Subscriptions are empty by default. External notifications are restricted to the configured private test owner. Passenger alerts are available in the authenticated dashboard.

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

## Railient on Vercel and Cognito

For the first deployment, keep the poller disabled. Check whether the resources already exist in Mumbai and use the existing Terraform state if they do. Project names and Cognito prefixes must match any existing deployment. Keep Terraform state outside Git and use access-controlled, encrypted remote state with locking for shared deployments.

Copy `terraform.tfvars.example` to `terraform.tfvars`, then set:

```hcl
region                = "ap-south-1"
data_mode             = "replay"
enable_demo_tick      = true
enable_poller         = false
prediction_mode       = "hybrid"
cognito_domain_prefix = "railient-unique-prefix"
cors_origins          = ["http://localhost:5173", "https://your-project.vercel.app"]
```

Use the exact Vercel production origin and a Cognito prefix available in the region. Setting the prefix creates a Cognito Lite pool, hosted login domain, public app client, and `railient/trips` scope. Hosted login supports account creation, email verification, recovery, and sign-in. The public app client uses authorization code flow with PKCE. API Gateway checks the issuer, client audience, and scope. IAM stays the default when both Cognito and `web_jwt` are unset. Existing JWT issuers can still use `web_jwt` independently. Owners are tied to issuer and subject, so changing issuers or switching from IAM does not transfer existing trips.

1. Authenticate with `aws login --region ap-south-1` or an existing `aws sso login --profile …` profile. Run `aws sts get-caller-identity` and verify the account.
2. Run `python3.12 -m scripts.deploy plan`. Review resource additions, changes, replacements and estimated cost before applying. `python3.12 -m scripts.deploy` applies, seeds missing timetable records, then checks `/health`.
3. Import the GitHub repository into Vercel and select `web` as the root directory. Use its Vite config, `npm ci`, `npm run build`, and `dist`. In Vercel Production environment variables, enter each value from `terraform -chdir=infra output -json frontend_env`. The outputs are browser configuration, not credentials. The Vercel rewrites cover the OAuth callback and nested trip routes.
4. Deploy to Vercel. Open its production URL, create and verify a Cognito test account, then sign in. Search for trains, create a trip, reload its details, exercise replay, and delete the trip. Use a second account in a separate browser profile to verify it cannot list, read or delete the first user's trip.
5. When replay passes, set `data_mode = "ntes"`, `enable_demo_tick = false`, and `enable_poller = true`. Re-plan before applying the change and redeploy Vercel with `VITE_DATA_MODE=ntes`. Check EventBridge invocations, poller logs, and a current journey's stored risk result. Confirm missing or stale NTES observations are reflected in the UI.

To disable polling, set `enable_poller = false` and apply against the same state. To tear down, first remove the Vercel deployment or disconnect its API, export any trip data you need, and review a `terraform plan -destroy` in the right account/workspace. Cognito deletion protection must be explicitly disabled in a separate reviewed apply before destroying its pool. Disable any private SNS subscription you no longer need.

### Private notification checks

The dashboard shows in-app alerts under each trip's owner. The shared SNS topic is for a single private test account. To run a private test, set `sns_private_test_owner` to `jwt:<issuer>#<Cognito sub>` and subscribe only an operator-controlled email with `alert_email`. Confirm the AWS subscription. External sends for other owners are blocked, including notices already queued. Leave both variables unset for public use. The SNS publish path is at least once and includes a stable event ID for downstream deduplication.

### Cost controls

The replay plan disables periodic Lambda invocations and keeps DynamoDB on demand. To add an account-wide actual spend email alert, set `monthly_budget = { usd = 10, email = "your-private-address@example.com" }` after confirming the threshold and recipient. This sends a notification at 80%; it does not cap spending.

At five-minute intervals a 30-day month has 8,640 poller invocations. At 4 GiB, a 30-second mean uses about 1.04 million GB-seconds. At an illustrative x86 Lambda rate of $0.00001667 per GB-second, that is about $17 in compute alone before allowances, or about $11 if the entire 400,000 GB-second monthly allowance is unused. Ten seconds per run uses about 346,000 GB-seconds. These examples exclude requests, storage, logs, Cognito, bandwidth and tax. Check actual Mumbai rates and duration after the pilot, and use a Vercel plan that permits your usage before enabling continuous polling.
