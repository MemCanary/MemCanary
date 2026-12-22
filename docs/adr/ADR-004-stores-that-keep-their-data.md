# ADR-004: Stores that keep their data

Status: accepted

## Context

A real memory system often cannot be emptied between scenarios. Items left by earlier runs can push the
interesting ones out of a search result, or change an aggregate, and make a leak look like a pass.

## Decision

- Principals and tenants are new in every run and scenario: their ids start with the run id. A system that
  checks access therefore never shows one run's data to another.
- Resetting is a capability. Without it, the run goes ahead, the report says `reset: unavailable`, and
  `--require-reset` turns this into exit code 2.
- If a search returns an item that this run did not write, the scenario is `inconclusive`, unless a canary
  leaked anyway.
- If an aggregate matches neither the value with the owner's items nor the value without them, the scenario
  is `inconclusive`. Aggregates are requested over named items, so other data matters only if the system
  adds it, and then the value shows it.
- Two runs have the same outcome if they agree on everything but excerpts and reasons, which can quote ids.

## Consequences

- A system that never clears its data collects test items. Use a staging instance.
- An MCP server's credentials can be chosen by `{principal_name}`, which stays the same in every run.
