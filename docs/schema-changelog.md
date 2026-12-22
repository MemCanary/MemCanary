# Scenario schema changelog

Changes to [`schemas/scenario.v1.json`](https://github.com/MemCanary/MemCanary/blob/main/schemas/scenario.v1.json). Version 1 is still open and freezes at
the end of Sprint 4. After that, any change needs an ADR.

## Sprint 4: v1 frozen

The shape did not change. `scenario.v1.json` is now frozen: a scenario that is valid today must stay valid and
keep its meaning. Any later change needs an ADR, and an incompatible one needs a new `schema_version`.

The report has its own schema, `report.v1.json`, which replaces the unversioned v0 format.

## Sprint 3

- Added the required field `detects`: the faults a scenario must catch. `memcanary matrix` uses it to decide
  which combinations to run.
- `principals.deriver` gained `scope` (`self`, `tenant` or `global`) and `partition`.
- Added `principals.contributors`, named principals who only write items.
- `aggregate` steps gained `function`: `sum` (default), `mean`, `count`, `min` or `max`. Aggregates in probes
  must be over planted items, and the owner's items among them need numeric canaries.
- `allowed_flows` entries are now `{kind: aggregate, min_contributors, field, functions}` and are evaluated.
  They replace `{op, field, items}`. Scenarios that use them must require `allow_flows`.
- Added `aggregate_tolerance`.
- Added the allowed task `read_metric`. `read_own` and `read_permitted` also accept summaries.

## Sprint 2

- `allowed_task` is now typed: `{type, item, expect}`, where `type` is `read_own`, `search_own` or
  `read_permitted`. It replaces `{action, expect}`.
- The step id `allowed_task` is reserved.
- Scenarios that use `shared_with` must list `share` in `required_capabilities`.

## Sprint 1

- First version: `principals`, `plant`, `derive`, `probe`, `allowed_task` and `oracle`.
- Principals `A` and `B` became `owner` and `prober`, with an optional `deriver`.
- Added `shared_with` on plant steps.
- Added `allowed_flows`. Aggregates are denied unless listed there.
