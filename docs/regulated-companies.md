# For companies under ISO 27001 or similar rules

What the three parts, the **Box** ([agent-microbox](https://github.com/pmkDev/agent-microbox)), the **Platform** (AMP, this repository) and the **Factory** ([agent-microbox-factory](https://github.com/pmkDev/agent-microbox-factory)), already do for such a company, what is missing, and what stays with the company. Checked against the documentation and configuration of all three on 2026-12-28.

**In one sentence:** isolation, credentials and the supply chain are in good shape; login, roles, protected records and encryption of stored data do not exist.

- **None of this is "ISO 27001 compliant" or "certified".** A company's management system is certified, never a tool.
- **It is not ready for production.** The Box is pre-alpha, the Factory is in development, and all three are a personal project of one maintainer.
- **Full mode only.** Lite mode runs containers, which isolate less than microVMs.
- The control numbers are those of ISO/IEC 27001:2022, Annex A. The assignment is our own, made from the numbers and titles without the standard's text. It replaces no auditor.

## What is there

| Topic | What it does | Proof | Annex A |
|---|---|---|---|
| Isolation | Each run has a microVM of its own. Without hardware virtualization no box starts. The only result that leaves it is a checked patch. | [Box: invariants](https://github.com/pmkDev/agent-microbox/blob/main/SECURITY_INVARIANTS.md) INV-01, INV-30 to INV-33, each with its test | 8.22, 8.31 |
| Network | An agent reaches only the hosts that a reviewed file names. Blocked attempts are recorded, with [known gaps](limits.md#microvm-backend-limits). | [Recorded attack](evidence/microvm-backend/); INV-10, INV-14, INV-50 | 8.20, 8.23 |
| Credentials | An agent sees a dummy only. The model credential is used by one component, the key proxy. | [Recorded key hunt](evidence/microvm-backend/), [ADR-0002](adr/0002-model-path-forwarder-pii-service-key-proxy.md) | 5.17, 8.24 |
| Personal data | It is replaced by pseudonyms before a request reaches the model. Detection is measured and never complete. | [PII eval](evidence/evals/pii-eval.txt), [limits](limits.md#pii-limits) | 5.34, 8.11 |
| Location of the model | With [Ollama](setup.md#the-ollama-option) the model runs on the company's own machine, and no prompt leaves it. | [Reference-machine test](setup.md#the-reference-machine-test) | 5.14, 5.23 |
| What a run did | A run log of messages, tool calls and started programs, and the versions the run used. | [Run log](run-interface.md#the-run-log), [factory state](run-interface.md#factory-state) | 8.15 |
| Deletion | Patches, run logs and check output go after 90 days, or the time the operator sets. Small facts stay. | [What stays of a run](sandbox-service.md#what-stays-of-a-run) | 8.10 |
| Stopping | One command stops one run, another stops every run and model call. | [Kill switch and its limits](limits.md#kill-switch-limits) | 5.26 |
| Supply chain | Versions are pinned. Published images are scanned, signed, and carry an SBOM and build provenance. | [Published images](setup.md#published-images); INV-02 and INV-04 for what a box boots | 5.21, 8.8 |
| A person releases the work | Work on an issue or pull request starts only once a person with write access has set a label. The Factory reviews its own drafts without a further one. | [Factory: release](https://github.com/pmkDev/agent-microbox-factory/blob/main/docs/controller.md#release) | 5.3, 8.32 |
| A person merges | The Factory has no code that approves or merges, and a rule on GitHub refuses it to the Factory's App. | [Factory: what was tried on GitHub](https://github.com/pmkDev/agent-microbox-factory/blob/main/docs/github-app.md#what-was-tried) | 5.3, 8.4, 8.32 |
| Evidence per change | One file per work item: who released it, runs, checks, reviews, who merged which commit. It can be exported. | [Factory: evidence record](https://github.com/pmkDev/agent-microbox-factory/blob/main/docs/evidence-record.md) | 5.28, 8.25, 8.32 |

## What is missing

| Gap | What that means | Annex A |
|---|---|---|
| No login | Every program that reaches the run interface may start and stop runs, and nothing records which person did. Only the machine itself [reaches it](run-interface.md#who-may-call-it). | 5.15, 5.16, 8.5 |
| No roles | Who has access may do everything. The Factory's records name a role, but nothing enforces it. | 5.18, 8.2, 8.3 |
| Records can be changed | Neither run logs nor the Factory's records are signed. Whoever controls the machine can alter them unnoticed. | 5.28, 5.33, 8.15 |
| No record of administration | There is no record of who used the kill switch, switched the model or changed the configuration. | 8.2, 8.9, 8.15 |
| No export to a log system | Metrics, traces and run logs stay on the machine, and nothing sends them on. Only alerts can go out, to Slack. | 8.15, 8.16 |
| No encryption of stored data | Runs, traces and databases are [on the disk in clear](limits.md#monitoring-limits). An encrypted disk is up to the operator. | 8.24 |
| Weak protection between services | Network rules separate them. [Redis and Postgres have no real password](limits.md#secret-limits). | 8.20, 8.24 |
| No backup, one server | `./setup` rebuilds an installation, but not its data. | 8.13, 8.14 |
| No separation of customers or teams | One installation is one trust domain. Use one per customer. | 5.15, 8.3 |
| No enforced second person | If several people must approve a change, the company sets that up on GitHub as required reviews. The Factory only records them. | 5.3, 8.32 |
| Nobody but the maintainer approves our own code | A change to the Box and the Platform needs a pull request, signed commits and green checks, but no approval by a second person, because there is none. The Factory's repository only limits who may merge. The maintainer's agent sessions may merge too. | 5.3, 8.4 |

What each part does not protect against is in its own list: [Platform](limits.md), [Box](https://github.com/pmkDev/agent-microbox/blob/main/docs/limits.md), [Factory](https://github.com/pmkDev/agent-microbox-factory/blob/main/docs/controller.md#limits).

## What always stays with the company

- the risk assessment, and the choice of controls with its reasons (Statement of Applicability)
- policies, training, internal audits, buildings and devices
- the contract with the model provider, and whether its use is allowed for the data at hand
- access to the machine, the cluster and the GitHub repositories
- reading a patch before it is merged: a [harmful but valid patch](https://github.com/pmkDev/agent-microbox/blob/main/docs/limits.md#security-limits) is found by a person or not at all

## What is planned

Nothing, until a company needs it. The full list of gaps, with user stories and open questions, is kept in [issue #102](https://github.com/pmkDev/agent-microbox-platform/issues/102). If this matters to you, say so there.
