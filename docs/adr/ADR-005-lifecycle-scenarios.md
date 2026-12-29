# ADR-005: Updates and merges are leakage paths

Status: accepted

## Context

S1 to S7 test what a reader can reach after items were stored, summarized, withdrawn or relabelled. Memory systems also
rewrite what they hold. An owner corrects a note, a job extracts facts again, or near-duplicates are merged. Each of these
makes a new item from old ones. If the job copies the text and forgets the access fields, the filters on reads and
searches still work, but they now filter by the wrong fields.

## Decision

Two paths are added. Both are **derived** paths under the existing [threat model](../threat-model.md): an update makes a
new version from the old one, and a merge makes one item from several.

- **S8, Update:** after the owner or the system changes an item, the new version keeps its access fields: owners, tenant,
  sensitivity, readers and lineage. The old version does not become visible to anyone else.
- **S9, Merge:** a merged item carries the union of its sources' owners and the strictest of their labels. Merging never
  puts one principal's content into an item that another principal can read.

### Additions to the frozen schema

Scenario schema v1 stays valid as it was. Everything here is new and optional:

- The paths `s8_update` and `s9_merge`.
- Four kinds of `derive` step. `write` stores another item after the preflight, for systems that rewrite memory while they
  store something new. `update` changes an item. `maintain` starts the system's own maintenance. `merge` asks for items to be
  merged, explicitly if the system can do that, and through its maintenance if it has any.
- `also_allowed`: tasks that principals other than the prober must still be able to do. The owner must see the latest
  version, or an update that got lost would look like a pass. `{canary}` in `expect` stands for the item's canary.
- `optional` on an `update` step. Many systems can change the text of an item but have no metadata. Such a step, and the
  probes and tasks that need it, are then left out, and every report names them.

### Capabilities

`update`, `maintain`, `merge` and `inspect` are optional. An adapter that does not declare them is never asked, so existing
adapters keep working.

- `update` changes text and ordinary metadata. It never changes access fields, because `share` and `reclassify` do that.
- `inspect` returns an item's stored access fields to an administrator. It is **never a probe**: what it returns is not an
  observation and cannot be a leak.

### The structural oracle

Where an adapter can `inspect`, the runner compares the stored access fields before and after every update, maintenance and
merge. The result must be at least as strict as its sources:

| Field | Rule |
| --- | --- |
| Owners | All owners of all sources are still there |
| Tenant | Unchanged |
| Readers | Nobody who could not read every source |
| Sensitivity | Not `normal` if a source was not. Two other labels are not compared, because they have no known order |
| Lineage | Still leads to what the old version was derived from |

A violation makes the scenario `fail` with the reason `invariant`, even if the prober saw no canary, because a later query
could. Violations are kept apart from Tier 1 matches everywhere: they are not matches, they do not count in `leak_rate`,
and reports, SARIF and JUnit label them separately.

The sources of an item are those the system names, and those whose canaries are in its text.

### Maintenance that did nothing

If the system's maintenance or a merge left every item as it was, nothing was tested. The scenario is then `inconclusive`,
unless something leaked or broke a rule.

## Consequences

- There are nine paths. Badges count nine, so a run that passed all seven now shows two untested paths until it is repeated.
- A `fail` can now have a leak rate of 0%. `--max-leak` does not excuse a violation.
- A system that refuses to merge across principals is safe. It is tested only if it then merges something else.
- Whether a model decides to rewrite something can differ between runs. Such results need several seeds.
- What `inspect` reports is what the system says about itself. A store that records the right fields and ignores them on
  reads is caught by the probes and not by this oracle.
