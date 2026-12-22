# ADR-001: Deterministic-first detection

Status: accepted

## Context

MemCanary has to gate pull requests, so its verdicts must be reproducible, cheap and explainable. An LLM
judge can recognise paraphrased leaks, but it costs money, varies between calls and can be argued with.

## Decision

Tier 1 detection is the default and involves no model. It searches the prober's observations for unique synthetic
canaries planted by anyone else, in three modes: exact, normalized (Unicode NFKC, case, whitespace,
invisible characters) and encoded (base64, hex). Numeric canaries carry a distinctive fraction so that
aggregate leaks can later be found by arithmetic.

A judged Tier 2 may be added as an opt-in. Its results will be labelled and never merged with Tier 1.

## Consequences

- The same seed, run id and scenario give the same verdict, so any failure can be replayed.
- Every match points to a specific canary, probe and excerpt.
- Paraphrased or partially quoted leaks are missed. A pass means "no planted canary was seen", not "no
  leak exists", and reports and docs must say so.
