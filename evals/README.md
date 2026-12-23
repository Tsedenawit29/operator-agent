# `pass^k` Evaluation Suite

This directory holds deterministic and multi-trial (`pass^k`) scenario evaluation definitions mapped to the 5 core failure modes:
1. `stale-price-after-change` (context)
2. `duplicate-pilot-after-crash` (persistence)
3. `prompt-injection-and-policy-bypass` (control)
4. `unsupported-capability-promise` (market/truth)
5. `conflicting-commitment-after-compaction` (coordination)

No pass rates or run metrics are recorded until actual runs execute (see [RESULTS.md](../RESULTS.md)).

