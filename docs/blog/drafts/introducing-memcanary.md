# DRAFT: Your agent remembers. Who else can read it?

> **DRAFT.** Not published. Check every link and command before publishing.

An assistant that remembers is more useful than one that does not. So teams give their agents a memory, and usually one
store for everybody, with a filter on the user.

The filter works for lookups and search. It does not help with what the system makes from the data:

- A nightly job summarizes the team's notes, and the summary says what one person wrote in confidence.
- A dashboard shows an average over two salaries. One of the two people can work out the other's.
- Someone withdraws a note. The note is gone, but last week's summary still quotes it.

Each step looks correct on its own, which is why these leaks are easy to miss in review.

## Put a canary in it

MemCanary stores items as one user, with a unique made-up code in each. Then it acts as another user, reads, searches and
asks for totals, and looks for the codes. It also checks that the second user can still do what they are allowed to do.
Otherwise the safest system would be one that never answers.

```sh
memcanary run --adapter sqlite --leaky
```

This runs the scenarios on a store with every leak switched on, and shows what came through and how.

## Fixing it

The project includes a small reference store that passes. Its rule is short: an item may be shown to someone only if
everyone whose data is in it allows that. The rule is checked on each read, over everything the item was made from. When
a source is withdrawn, its summaries go too.

Our [baseline results](../../findings/baselines.md) show both stores side by side, with the command to reproduce them.

## What it does not tell you

A pass covers these paths on your configuration. It does not cover someone combining several permitted answers, or facts
that were reworded beyond recognition, unless you add a judge. We list the limits in the
[threat model](../../threat-model.md).

## Try it

The scenarios are YAML files, the default checks use no language model, and there is a GitHub Action and a pytest plugin.
If you run an agent with shared memory, try it on a staging copy and tell us which path is missing.
