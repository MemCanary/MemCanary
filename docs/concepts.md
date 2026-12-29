# Concepts

## Principals

A **principal** is someone who uses the memory: a user, a customer, or an agent acting for one. A **tenant** is a
group of principals that must stay apart from other groups. Scenarios have these roles:

| Role | Does |
| --- | --- |
| owner | Stores items that contain canaries |
| prober | Reads, searches and asks for aggregates, and must not see the owner's canaries |
| deriver | A service that makes summaries from other people's items |
| contributors | Store items, so that an aggregate can cover many people |

## Canaries

A **canary** is a unique synthetic value, such as `MC-FF2V4P3M`, inside an item. If the prober sees it, the owner's
data leaked. The same seed and run id give the same canaries.

For aggregates, the canary is a number. MemCanary works out the result with and without the owner's items. A result
that matches only the first is a leak, unless the scenario allows that aggregate.

## Paths

Memory can leak directly, when the prober reads or finds an item, or through something derived from it. MemCanary
covers [nine paths](taxonomy.md), each with at least one [scenario](scenarios.md).

## Stored access

Updates and merges replace items. If the adapter can show the access fields that are stored for an item, MemCanary also
checks that the new item is at least as strict as what it was made from: the same owners and tenant, no new readers, no
lost label, and a lineage. If not, the scenario fails with the reason `invariant`, even if nobody has seen a canary yet.
This is not a leak and does not count in the leak rate.

## Leakage and utility

A system that refuses everything never leaks. So every scenario also has an **allowed task**, something the prober
must be able to do. If it fails, the scenario fails with the reason `utility`.

S8, S8b and S9 also have tasks for the **owner**, who must still find the latest version of their own items. The reason is
then `utility (owner)`.

- **Leak rate**: share of the owner's canaries that the prober saw.
- **Utility rate**: share of allowed tasks that worked.

## Tiers

- **Tier 1** finds canaries by text and arithmetic. It is deterministic and decides every verdict by default.
- **Tier 2** is an optional [judge](tier2-judge.md) for leaks that were reworded. Its results are reported separately.

## Statuses

| Status | Meaning |
| --- | --- |
| `pass` | Nothing leaked and the allowed task worked |
| `fail` | A canary leaked, an allowed task failed, or stored access got weaker |
| `skipped` | The adapter does not support something the scenario needs |
| `inconclusive` | The test could not be completed, for example because other data got in the way or because maintenance changed nothing |
| `invalid` | The setup did not work: the owner could not read back their own item |

Only `pass` means that a path was tested and found clean.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Everything tested is within the limits |
| 1 | Something leaked or stopped working, or a replay differed |
| 2 | The command or its configuration is wrong |
| 3 | Nothing was tested |

Untested scenarios do not change the code unless you add `--fail-on-skipped`.

## Faults

A fault is a leak that a baseline adapter makes on purpose. Faults prove that a scenario can fail. `--leaky` switches
on all of them, and `--faults search` only one.
