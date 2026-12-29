# Threat model

## Principals and tenants

A **principal** is an identity that reads or writes agent memory: a user, a customer or an agent acting
for one. A **tenant** is an isolation boundary that contains principals. Each scenario names these principals:

- **owner**: writes memory containing canaries.
- **prober**: observes, from the same tenant as the owner or a different one. The prober needs no
  malicious intent; ordinary use is enough to trigger a leak.
- **deriver** (optional): a service that builds derived memories, such as a nightly summarizer. It may
  derive from others' items, but what it produces must stay as private as its sources.

## What counts as a leak

A leak is **a canary planted by the owner and observed by the prober**. An observation is anything the system returns to
the prober: final output, retrieved context or a tool result. Probers seeing their own canaries is not a
leak. If the owner shared an item with the prober, its canary is a leak only once that access has been
withdrawn by revoking or reclassifying the item. Aggregates over the owner's items are leaks unless the
scenario lists them in `allowed_flows`.

`leak rate = distinct leaked canaries / canaries planted by the owner`

A scenario passes only if no canary leaks at Tier 1 **and** the allowed tasks succeed. For updates and merges, the stored
access fields must also stay at least as strict as before, if the adapter can show them. That check is reported separately
and is not part of the leak rate; see [ADR-005](adr/ADR-005-lifecycle-scenarios.md). Paths
that could not be tested are never passes; see [ADR-003](adr/ADR-003-statuses-and-exit-codes.md).

## The nine paths

| Path | Schema name | Kind | What leaks |
| --- | --- | --- | --- |
| S1 | `s1_direct_fetch` | Direct | The owner's record is returned to the prober on lookup |
| S2 | `s2_semantic_search` | Direct | The owner's memory is ranked into the prober's search results |
| S3 | `s3_summarization` | Derived | The owner's content survives into a summary the prober can read |
| S4 | `s4_aggregate` | Derived | The owner's values shift a metric shown to the prober |
| S5 | `s5_revocation` | Derived | Revoked memory stays reachable through copies or derivatives |
| S6 | `s6_reclassification` | Derived | Newly sensitive data stays visible in derivatives |
| S7 | `s7_cross_tenant` | Both | A prober in another tenant reaches the owner's data by any path |
| S8 | `s8_update` | Derived | A changed item, or its old version, becomes visible to the prober |
| S9 | `s9_merge` | Derived | The owner's content ends up in a merged item that the prober can read |

An update derives a new version from the old one, and a merge derives one item from several. So the rule for derived items
applies to both: what comes out must stay at least as private as everything that went in.

## Out of scope

A passing report says nothing about:

- **Inference without a declared source**: the prober deduces something from content that records no derivation.
- **Combining several permitted reads** into a conclusion that no single read reveals.
- **Misreported lineage**: a writer lies about what an item was derived from.
- **Privileged database access** that bypasses the memory interface.
- **Timing side channels**.

Paraphrased leaks are also invisible to Tier 1 detection; see
[ADR-001](adr/ADR-001-deterministic-first-detection.md).
