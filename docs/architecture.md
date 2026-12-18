# System architecture

Fog Mode has two independent execution paths: offline domain replay and the AWS monitoring runtime.

## Offline domain path

A scenario produces timestamped station boards and exception signals. The observation layer tracks freshness and history per train run. Delay propagation and transfer distributions feed the risk engine, which computes missed-connection estimates and recovery options. The state machine applies hysteresis and generates alert intents; replay records expose the resulting timeline as JSON.

## Cloud runtime

The HTTP API validates two-leg trips and stores them in DynamoDB. EventBridge invokes a worker that groups near-term trips by interchange, fetches running observations, and conditionally updates persisted state. The notifier publishes via SNS. The timetable cache and background refresh jobs manage curated route data and exceptions.

## Integration boundary

The [risk adapter](../backend/handlers/risk_adapter.py) maps each stored journey and its observation history to a domain tick. State and alert intents are committed together. Replay uses its own simulated clock, separate per-user state and no delivery queue.

## Deployment

Terraform defines API Gateway, Lambda, DynamoDB, EventBridge, IAM and SNS. Polling stays disabled until live data, adapter behavior, deployment and authorization have been validated. Refer to [integration boundaries](integration.md) and [infrastructure](../infra/README.md).
