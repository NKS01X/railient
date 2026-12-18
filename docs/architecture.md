# System architecture

Fog Mode has two independent execution paths: offline domain replay and the AWS monitoring runtime.

## Offline domain path

A scenario produces timestamped station boards and exception signals. The observation layer tracks freshness and history per train run. Delay propagation and transfer distributions feed the risk engine, which computes missed-connection estimates and recovery options. The state machine applies hysteresis and generates alert intents; replay records expose the resulting timeline as JSON.

## Cloud runtime

The HTTP API validates two-leg trips and stores them in DynamoDB. EventBridge invokes a worker that groups near-term trips by interchange, fetches running observations, and conditionally updates persisted state. The notifier publishes via SNS. The timetable cache and background refresh jobs manage curated route data and exceptions.

## Integration boundary

The current cloud risk adapter expects a JSON-compatible evaluate_trip entry point. The imported domain engine provides a typed engine and replay runner, so a mapping between persisted trip/observation data and domain types is still required. Provider interfaces also differ: live delay readings and station boards must be translated without inventing freshness or cancellation status. The alert outbox contract is present but not yet wired into a durable cloud transaction.

## Deployment

Terraform defines API Gateway, Lambda, DynamoDB, EventBridge, IAM and SNS. Polling stays disabled until live data, adapter behavior, deployment and authorization have been validated. Refer to [integration boundaries](integration.md) and [infrastructure](../infra/README.md).
