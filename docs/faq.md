# FAQ

**Does a pass mean that my system is safe?**
No. It means that these scenarios did not leak on this configuration. The [threat model](threat-model.md) lists what is
out of scope.

**Does MemCanary call a language model?**
Not by default. You can add one as a [Tier 2 judge](tier2-judge.md).

**Can I run it against production?**
Please don't. It writes test items, and a leaky system can copy other people's data into the ledger and the report.

**Why did a scenario fail with the reason `utility`?**
The prober could not do something they are allowed to do, such as read their own note. That usually means that access
rules are too strict.

**Why is everything `skipped`?**
The adapter does not support what the scenarios need. For an MCP server, map more tools.

**Why is a scenario `inconclusive`?**
Something got in the way. Common causes are items from other runs in the search results, and an index that had not
caught up. See [slow stores](adapters.md#slow-stores).

**How is it different from checking the tenant filter in a unit test?**
A unit test checks a filter you know about. MemCanary also checks what is made from the data: summaries, aggregates,
and what remains after someone withdraws access.

**Do you publish results for memory products?**
Only for issues that are already public, framed as detecting a known issue, crediting the reporters, and after notifying the
maintainers. There are no rankings or comparisons, because a result depends on how a product is set up and used.
