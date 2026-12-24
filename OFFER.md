# Product Offer Catalog

All offers below are derived directly from `registries/products/*.yaml` so sales copy, agent prompts, and product definitions never disagree.

---

## 1. Delivery Harness Pilot (`delivery-harness`)
- **Tagline:** Deterministic spec-to-delivery evaluation and packaging harness fulfilled via Factory contract v1.
- **Summary:** A scoped engineering pilot using the delivery harness to run repeatable, contract-checked artifact builds and verification suites via Factory contract v1.
- **Pricing Version:** `2026-01-v1`
- **Delivery Channel:** `factory_contract_v1` (SKU: `delivery-harness-pilot-v1`, expected fulfillment: 5 days, status poll interval: 12h)

### Pricing
| Tier | Price (USD) | Billing Unit | Turnaround | Included Scope |
| --- | ---: | --- | ---: | --- |
| Scoped Pilot | $1,500 | one-time pilot | 5 days | One scoped repository pipeline executed and verified through Factory contract v1 with final status report. |

### Evidence-Backed Capabilities
| Claim ID | Capability Claim | Evidence Source | Status |
| --- | --- | --- | --- |
| `cap-dh-factory-v1` | Accepts structured work orders and reports deterministic status transitions via Factory contract v1. | `[PENDING: supply real repository evidence path]` | `pending_evidence_path` |
| `cap-dh-verification-suite` | Produces verifiable run artifacts and pass/fail checks from the delivery harness. | `[PENDING: supply real repository evidence path]` | `pending_evidence_path` |

### Explicitly Out of Scope (Non-Capabilities)
- SOC 2 Type II, HIPAA, or ISO 27001 compliance certification
- 24/7 on-call production SRE support or uptime SLAs
- Direct deployment into customer production AWS/GCP/Azure accounts
- Custom LLM pre-training or GPU cluster provisioning
- Unbounded feature development outside the scoped pilot contract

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
