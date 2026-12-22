# Good first issues

Small, self-contained tasks. Each says how you know that it is done. Open an issue before you start, so that nobody does
the same work twice.

1. **Median in aggregates.** Add `median` to `Function` in `aggregates.py`. The scenario schema is frozen, so this needs
   a short ADR first. *Done when* every baseline adapter passes the conformance test with it.
2. **Explain a skipped scenario.** The report names the missing capability. Add a link to the page that explains it.
   *Done when* the text, Markdown and HTML reports show it.
3. **CSV importer.** Read the same fields as `jsonl` from a CSV file with a header. *Done when* the sample round-trips.
4. **Full-text search in the governed store.** Use SQLite FTS5 without letting hidden items affect the ranking. *Done
   when* the acceptance suite passes.
5. **JUnit output.** Add `--format junit` for CI systems that read it. *Done when* a test checks the XML of a failing run.
6. **Example mapping for another MCP memory server.** Use a public server that runs locally. *Done when* the mapping loads
   in a test. Do not include results.
7. **Colour in the text report.** Only on a terminal, and never as the only sign of a status. *Done when* piped output
   is unchanged.
8. **A chain of summaries.** Write a scenario in which a summary of a summary outlives its revoked source. *Done when* it
   fails under the `revoke` fault and passes on every strict adapter.
