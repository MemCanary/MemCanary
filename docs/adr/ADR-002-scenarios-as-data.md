# ADR-002: Scenarios as data

Status: accepted

## Context

Leakage scenarios are useful beyond this harness, for example in red-team frameworks and conformance
suites. Scenarios written as Python would tie them to our runner and require running code to review them.

## Decision

A scenario is a YAML file validated against a versioned schema (`schema_version: 1`). The Pydantic models
in `scenario.py` are the source of truth, and a JSON Schema is exported to `schemas/scenario.v1.json` with
a test that keeps it current. Unknown keys are errors. Scenarios never contain canary values, only a
`{canary}` placeholder that the runner fills from the generator.

## Consequences

- Scenarios can be reviewed, shared and validated without Python.
- A typo fails loudly instead of silently weakening a test.
- New kinds of step need a schema change. Changing the shape requires maintainer approval, and a breaking
  change requires a new `schema_version`.
- Rules that span fields, such as references to known steps, are enforced by the loader and are not
  expressed in the JSON Schema.
