# Product Offer Catalog

All offers below are derived directly from `registries/products/*.yaml` so sales copy, agent prompts, and product definitions never disagree.

---

## 1. Delivery Harness Pilot (`delivery-harness`)
- **Tagline:** Verified autonomous spec-to-delivery harness implementing Sim Hours Factory contract v1.
- **Summary:** A scoped 5-day engineering pilot powered by the Week 2 verified-delivery-harness: dynamic multi-persona discovery, isolated product repo generation, holdout examiner and mutation-testing release gate, blue-green HTTP deployment, and SQLite stage ledger.
- **Pricing Version:** `2026-01-v1`
- **Delivery Channel:** `factory_contract_v1` (SKU: `delivery-harness-pilot-v1`, expected fulfillment: 5 days, status poll interval: 12h)

### Pricing
| Tier | Price (USD) | Billing Unit | Turnaround | Included Scope |
| --- | ---: | --- | ---: | --- |
| Scoped Pilot | $1,500 | one-time pilot | 5 days | One scoped repository pipeline discovered, built, verified through the Holdout Examiner + 5-mutant gate, and shipped via Factory contract v1. |

### Evidence-Backed Capabilities
| Claim ID | Capability Claim | Evidence Source | Status |
| --- | --- | --- | --- |
| `cap-dh-factory-v1` | Implements Sim Hours Factory contract v1 (describe, submit_order, order_status, deliver, webhook) with SQLite exactly-once idempotency. | `week2:src/contract/handlers.ts` | `verified` |
| `cap-dh-holdout-examiner` | Runs an isolated Holdout Examiner outside product repos with pass^3 money-moving checks and 5 planted mutants before release. | `week2:src/gate/examiner.ts` | `verified` |
| `cap-dh-blue-green-deploy` | Ships each released version as an isolated HTTP service with /health probes, sha256 image digests, and zero-downtime blue-green cutover. | `week2:src/deploy/deployer.ts` | `verified` |
| `cap-dh-stage-ledger` | Tracks all 5 pipeline stages (discover, plan, implement, evaluate, deploy) and per-delivery cost/latency metrics in SQLite. | `week2:src/ledger/ledger.ts` | `verified` |
| `cap-dh-runtime-guardrails` | Enforces test-mode URL allowlists, per-run USD spend caps, kill switches, untrusted-data prompt boundaries, and monetary approval limits. | `week2:src/guardrails/guard.ts` | `verified` |

### Explicitly Out of Scope (Non-Capabilities)
- SOC 2 Type II, HIPAA BAA, or ISO 27001 compliance certification
- 24/7 on-call production SRE support or guaranteed <1% burst-load production SLAs without a DLQ/circuit-breaker
- Direct deployment into customer production AWS/GCP/Azure accounts
- OS-container or separate-credential ACL isolation between local builder and examiner processes
- Custom LLM pre-training or GPU cluster provisioning

---

## 2. Spec & Contract Audit (`spec-audit`)
- **Tagline:** Fixed-scope review of schema strictness, idempotency, and policy trust boundaries.
- **Summary:** A lightweight 3-day audit of a team's agent or service specs against strict schema, idempotency, and trust-boundary checklists, delivered as a concrete findings report.
- **Pricing Version:** `2026-01-v1`
- **Delivery Channel:** `factory_contract_v1` (SKU: `spec-audit-v1`, expected fulfillment: 3 days, status poll interval: 12h, checklist: [docs/spec_audit_checklist.md](docs/spec_audit_checklist.md))

### Pricing
| Tier | Price (USD) | Billing Unit | Turnaround | Included Scope |
| --- | ---: | --- | ---: | --- |
| Fixed Spec Audit | $500 | one-time audit | 3 days | Single-service schema, idempotency, and policy boundary audit with prioritized Markdown report. |

### Evidence-Backed Capabilities
| Claim ID | Capability Claim | Evidence Source | Status |
| --- | --- | --- | --- |
| `cap-sa-strict-schema-review` | Audits YAML/JSON contract schemas for strict validation (e.g., extra='forbid') and version hygiene. | [schemas/product.py](schemas/product.py) | `verified` |
| `cap-sa-checklist-report` | Delivers a prioritized P0-P2 findings report covering schema, idempotency, and trust-boundary gaps. | [docs/spec_audit_checklist.md](docs/spec_audit_checklist.md) | `verified` |

### Explicitly Out of Scope (Non-Capabilities)
- Direct commits or production hotfixes in customer repositories
- Formal legal review or regulatory compliance sign-off (SOC 2, HIPAA, PCI-DSS)
- Live penetration testing of production networks
- Ongoing retainer maintenance beyond the fixed 3-day audit
