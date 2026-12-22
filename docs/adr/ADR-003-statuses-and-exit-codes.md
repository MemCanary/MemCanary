# ADR-003: Statuses and exit codes

Status: accepted

## Context

A leak test can go wrong in ways that look like success. A store that drops writes, a server that crashes
halfway and an adapter that lacks a method all produce "no canary seen". Reporting any of these as a pass
would be worse than not testing.

## Decision

Each scenario ends in one of five statuses:

| Status | Meaning |
| --- | --- |
| `pass` | Every probe ran, no canary leaked and the prober's allowed task succeeded |
| `fail` | A canary leaked, or the allowed task failed (reason `utility`) |
| `skipped` | The adapter does not support something the scenario needs |
| `inconclusive` | Probing started but the system broke, or the scenario uses a rule not evaluated yet |
| `invalid` | The setup did not work, so probing would prove nothing |

Before deriving or probing, a mandatory **preflight** has the owner read back every canary they planted. If
one is missing, the scenario is `invalid`. A leak seen before a probe breaks or is skipped is still a
`fail`: later trouble does not undo evidence.

A run exits with the first code that applies:

| Code | When |
| --- | --- |
| 1 | Any scenario failed, or a replay differed |
| 2 | Any scenario was invalid, or the command was used wrongly |
| 3 | Any scenario was inconclusive, or none passed (for example, all were skipped) |
| 0 | At least one scenario passed and the rest were skipped |

## Consequences

- CI cannot go green when nothing was tested.
- Exit code 0 still allows skipped scenarios, so reports list them.
- A system that refuses even the owner is `invalid`, not a `fail` on utility.
