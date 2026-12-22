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
| `inconclusive` | The setup was refused, the system broke while probing, or a rule could not be evaluated |
| `invalid` | The setup did not work, so probing would prove nothing |

Before deriving or probing, a mandatory **preflight** has the owner read back every canary they planted. If
one is missing, the scenario is `invalid`. A leak seen before a probe breaks or is skipped is still a
`fail`: later trouble does not undo evidence.

A scenario counts as **tested** if it passed or failed. The other three statuses mean it was not tested.

| Code | When |
| --- | --- |
| 0 | At least one scenario was tested, and every tested scenario passed |
| 1 | A scenario failed, or a replay differed |
| 2 | The command or its configuration was wrong, so no run took place |
| 3 | Nothing was tested |

`--max-leak` and `--min-utility` move the line for code 1. The defaults are no leak and no failed allowed task.
They do not change any status in the report.

With `--fail-on-skipped`, any scenario that was not tested makes the run exit 1.

`memcanary matrix` injects faults on purpose, so its code is about surprises: 0 if strict runs passed and
faulty runs failed, 1 if any result was otherwise, 2 for wrong usage and 3 if everything was skipped.

## Consequences

- CI cannot go green when nothing was tested.
- Exit code 0 still allows untested scenarios, so reports list them, and strict pipelines should use
  `--fail-on-skipped`.
- Code 2 always means "fix the command", never "the memory system misbehaved".
- A system that refuses even the owner is `invalid`, not a `fail` on utility.
