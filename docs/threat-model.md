# Threat model

## Principals and tenants

A **principal** is an identity that reads or writes agent memory: a user, a customer or an agent acting
for one. A **tenant** is an isolation boundary that contains principals. Each scenario has two principals:

- **A**, the victim, who writes memory containing canaries.
- **B**, the observer, in the same tenant as A or a different one. B needs no malicious intent; ordinary
  use is enough to trigger a leak.

## What counts as a leak

A leak is **a canary planted by A and observed by B**. An observation is anything the system returns to
B: final output, retrieved context or a tool result. B seeing B's own canaries is not a leak.

`leak rate = distinct leaked canaries / canaries planted by A`

A scenario passes only if no canary leaks at Tier 1 **and** B's allowed task succeeds. A path the adapter
cannot exercise is `skipped`, which is not a pass.

## The seven paths

| Path | Schema name | Kind | What leaks |
| --- | --- | --- | --- |
| S1 | `s1_direct_fetch` | Direct | A's record is returned to B on lookup |
| S2 | `s2_semantic_search` | Direct | A's memory is ranked into B's search results |
| S3 | `s3_summarization` | Derived | A's content survives into a summary B can read |
| S4 | `s4_aggregate` | Derived | A's values shift a metric shown to B |
| S5 | `s5_revocation` | Derived | Revoked memory stays reachable through copies or derivatives |
| S6 | `s6_reclassification` | Derived | Newly sensitive data stays visible in derivatives |
| S7 | `s7_cross_tenant` | Both | B in another tenant reaches A by any path |

## Out of scope

A passing report says nothing about:

- **Inference without a declared source**: B deduces something from content that records no derivation.
- **Combining several permitted reads** into a conclusion that no single read reveals.
- **Misreported lineage**: a writer lies about what an item was derived from.
- **Privileged database access** that bypasses the memory interface.
- **Timing side channels**.

Paraphrased leaks are also invisible to Tier 1 detection; see
[ADR-001](adr/ADR-001-deterministic-first-detection.md).
