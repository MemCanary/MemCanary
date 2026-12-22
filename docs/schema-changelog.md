# Scenario schema changelog

Changes to [`schemas/scenario.v1.json`](../schemas/scenario.v1.json). Version 1 is still open and freezes at
the end of Sprint 4. After that, any change needs an ADR.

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
