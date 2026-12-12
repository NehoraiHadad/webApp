# OmegaApp architecture

OmegaApp runs Flask and SQLite on one application host. The web process renders RTL pages and JSON endpoints. Explicit worker processes handle approved UCS and Dell changes and retryable DCIM/Jira delivery. Work state is persisted in SQLite so that a process restart cannot turn an unconfirmed external write into a new dispatch.

```mermaid
flowchart LR
    UI["Browser and chat"] --> API["Flask routes and capabilities"]
    API --> UseCases["Panel, roster and automation services"]
    UseCases --> DB[("SQLite")]
    UseCases --> Clients["Validated adapters"]
    DB --> Jobs["Persisted work and events"]
    Jobs --> Workers["Workers"]
    Workers --> Clients
    Clients --> Systems["UCS Central, Dell iDRAC, IT Advisor, Jira and model"]
```

| Domain | Application boundary | External contract |
| --- | --- | --- |
| UCS | The planner binds server serial, registered domain, profile, policy and approved compatibility rules. The manager persists the plan, approval and history. The worker revalidates before dispatch and verifies the result after reconciliation. | Cisco UCS Central XML and effective maintenance policy. TLS uses the configured trust bundle and the transport limits connection and read times. |
| Dell iDRAC | The hardware lookup selects a configured target by alias or Service Tag. The Dell adapter verifies live identity before returning health, power and firmware facts. | Redfish over verified HTTPS with a reviewed SimpleUpdate package and a manually managed reset window. The worker verifies the task, installed version and system health. The shared Redfish transport follows resource links within the configured origin and bounds collection reads. |
| IT Advisor | Inventory is staged before it is applied. A durable panel queue holds desired changes and the expected ITA values. The route engine and reservation path share normalized port data. | The local Swagger describes search capabilities. Extra sensor and custom-property behavior must be validated for the installed version and service account. |
| Jira | Local reporting is independent of availability. A persisted request and correlation value track creation, conflicts and uncertain outcomes. Synchronization persists progress after pages are processed. | Cloud and Data Center differ in authentication, search and field payloads. JSM request types use the request API. |
| Inventory and power | Normalize measurements and identifiers before presenting them to dashboards or synchronizing with ITA. Retain provenance and last-known-good state. | JSON inventory from the configured drop directory. Read file timestamps and validate fields before replacing the local snapshot. |
| Duty roster | Calendar and scheduler derive from saved assignments plus documented constraints. Identity and shift boundaries remain stable across iCalendar exports. | ICS export, with UTC instants calculated using the roster time zone. |
| Chat | An authenticated conversation owns its state, deadline and request receipts. A typed registry dispatches authorized searches and firmware drafts. | The configured model endpoint receives bounded, task-relevant content and does not approve firmware execution. |

## Links between operations

The server context endpoint reads open issues, Jira keys and the signed-in user's recent firmware jobs in SQLite using the exact trimmed serial. Search, inventory, maintenance and issue views reuse it. Rack searches link to topology and inventory filters. Home and issue views use the same shift calculation, including overnight assignments.

Both hardware adapters must journal a verified result for the current attempt. Completion atomically enqueues an optional IT Advisor observation keyed by job, serial and component. The exclusive automation worker reconciles the pinned asset before each write and verifies the new value afterwards. Manual retries use that same queue. The hardware job retains its own terminal state. A newer verified observation supersedes pending deliveries for that component.

## Asset and change coordination

Schema version 4 adds a local hardware registry, lifecycle revisions, campaign membership, shift notes and operational events. The registry assigns a UUID to each validated serial. Strong identifiers such as a DCIM ID cannot silently move between serials. Only a complete inventory snapshot can mark an absent asset as missing. [Provider adapters](providers/README.md) fetch optional read-only observations on demand.

Standalone changes and campaign approvals share admission checks. Campaign membership prevents individual dispatch. A campaign orders existing jobs and groups their approval in one transaction per wave. The worker checks eligibility again when it claims a job. Each hardware adapter then revalidates the approved plan. The Jira change key is a reference. Creating a campaign does not create a Jira issue.

Operational events are recorded by SQLite triggers alongside the originating change. Notification rules and read markers belong to the signed-in account. Shift notes are stored by date, while open work on the handoff page reflects current state.

## Deployment and diagnostics

- The database backup command uses the SQLite online backup API. Upgrade scripts are transactional and versioned. Use matching code and data versions when restoring a deployment.
- Database transactions and file locks coordinate the web and worker processes on one host. Do not assume single-host locks coordinate between independent deployments.
- Enable downstream writes separately after verifying that service's contract. The diagnostics command uses only read operations. The readiness endpoint checks the local database version without sending requests to downstream systems.
- Application error responses carry a request identifier. Process-specific UTC log files avoid shared rotation. Automation, panel delivery and Jira job records are the source for operational state.

[Install, verify and run the application](../README.md) · [Compose and metrics](../DEPLOYMENT.md)
