# MemCanary

**Is your agent memory porous?**

AI agents remember things across sessions, and many users often share one memory store. MemCanary tests whether one
user's memory can reach another, directly or through summaries, aggregates and revocations.

It plants unique synthetic values, called canaries, as one user. Then it acts as another user and looks for them in
everything the memory system returns.

![Canaries leaked by a leaky store and by the governed store, by scenario](assets/leak-then-fix.svg)

*Drawn by `scripts/make_hero_chart.py` from real runs.*

- **Start here:** [Quickstart](quickstart.md)
- **Understand it:** [Concepts](concepts.md) and [the seven leakage paths](taxonomy.md)
- **Test your system:** [Adapters](adapters.md) and [Writing an adapter](writing-an-adapter.md)
- **Keep it tested:** [CI integration](ci.md)
