# Spec & Contract Audit Checklist

This checklist is the canonical evidence and delivery specification for the `spec-audit` product (`registries/products/spec-audit.yaml`).

## Deliverables Included in a Spec Audit
1. **Schema Strictness Review**
   - Verify all external contract boundaries reject undeclared fields (`extra="forbid"` or equivalent strict validation).
   - Flag ambiguous optional fields, unvalidated string enums, and missing version identifiers.
2. **Idempotency & Failure-Mode Review**
   - Identify every side-effecting call (webhooks, outbound messages, order submissions, payment triggers).
   - Verify each side effect has a deterministic idempotency key and safe retry semantics across process crashes.
3. **Policy & Trust-Boundary Audit**
   - Separate trusted system/registry instructions from untrusted external user/customer text.
   - Verify hard-blocked invariants (e.g., opt-outs, kill switch, unapproved spend/discount limits) cannot be overridden by prompt content.
4. **Actionable Findings Report**
   - Concise Markdown report listing severity (`P0`–`P2`), exact file/contract references, and concrete patch recommendations within 3 business days.

## Explicitly Out of Scope
- Implementing production code changes directly in the customer's repository.
- Providing formal legal, HIPAA, PCI-DSS, or SOC 2 Type II compliance certification.
- Live penetration testing of production infrastructure.

