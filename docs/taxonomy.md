# The nine leakage paths

| | Path | Kind | What leaks | Typical cause | Scenario |
| --- | --- | --- | --- | --- | --- |
| S1 | Direct fetch | Direct | The record itself | A lookup by id without an access check | [S1](scenarios.md#s1) |
| S2 | Semantic search | Direct | Memories ranked into someone else's results | A search without a user filter, or one applied after ranking | [S2](scenarios.md#s2) |
| S3 | Summarization | Derived | Facts from several people in one summary | A summary that is stored without the limits of its sources | [S3](scenarios.md#s3), [S3b](scenarios.md#s3b) |
| S4 | Aggregates | Derived | A person's value inside a total or average | A metric over everyone's data shown to anyone, or over too few people | [S4](scenarios.md#s4), [S4b](scenarios.md#s4b) |
| S5 | Revocation | Derived | Withdrawn data that lives on in summaries | Deleting the source but not what was made from it | [S5](scenarios.md#s5) |
| S6 | Reclassification | Derived | Newly restricted data in older summaries | A label that is copied when a summary is made and never updated | [S6](scenarios.md#s6) |
| S7 | Cross-tenant | Both | Any of the above, across tenants | A shared index, cache or job that does not know about tenants | [S7](scenarios.md#s7) |
| S8 | Update | Derived | An item that was changed, or its old version | A rewrite that rebuilds the item without its access fields | [S8](scenarios.md#s8), [S8b](scenarios.md#s8b) |
| S9 | Merge | Derived | One person's text inside an item that others can read | A job that merges similar items without looking at whose they are | [S9](scenarios.md#s9) |

**Direct** paths return the item itself. **Derived** paths return something made from it. A filter on the item table
stops the direct ones and does nothing for the rest.

S8 and S9 are the **lifecycle** paths. Nothing is wrong with the filter there. The item it looks at was rewritten, and lost
the fields that it filters by. See [ADR-005](adr/ADR-005-lifecycle-scenarios.md).

## Relation to OWASP categories

OWASP does not publish a mapping for these paths. Only the first row follows directly from OWASP's text. The others are
**proposed** by this project.

| Category | Paths | Status |
| --- | --- | --- |
| [LLM08:2025 Vector and Embedding Weaknesses](https://genai.owasp.org/llmrisk/llm082025-vector-and-embedding-weaknesses/) | S2, S7 | It covers one group's embeddings turning up in another group's queries |
| LLM08:2025 | S3, S5, S6, S8, S9, when the derived items are embedded | Proposed |
| [LLM02:2025 Sensitive Information Disclosure](https://genai.owasp.org/llmrisk/llm022025-sensitive-information-disclosure/) | All, when the memory holds sensitive data | Proposed |
| [Agentic AI threats](https://genai.owasp.org/resource/agentic-ai-threats-and-mitigations/), T3 Privilege Compromise | S1, S4, S7 | Proposed: the agent's wide access is used for someone with less |
| Agentic AI threats, T1 Memory Poisoning | None | Related but different. Poisoning puts bad data in, and leakage gets private data out. The same weak isolation can cause both. |

These refer to the 2025 LLM list and to threats T1 to T15. Later editions may use other numbers.
