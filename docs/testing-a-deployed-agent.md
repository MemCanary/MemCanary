# Testing a deployed agent

If you cannot reach the memory of an agent, you can test it the way its users do: in chat.

!!! warning "Test only what you may test"

    Use this only on systems that you own or are authorized to test, and use a staging copy. MemCanary writes
    synthetic notes to the agent as several users, and a leaky agent can put other people's data into the report.

## Set up

```sh
pip install "memcanary[http]"
memcanary init --http-agent                                       # writes http-agent.yaml
memcanary run --adapter http-agent --config http-agent.yaml
```

The file explains every setting. The two that matter most are:

- **Where to send messages.** `openai-chat` suits agents with an OpenAI-compatible endpoint, `generic-json` most others.
  Both can be changed.
- **Who is talking.** `{principal_id}` must end up where your agent reads the user's identity: a body field, a header or
  the query. If every user needs their own key, use `${AGENT_KEY_{principal_name}}`.

Write secrets as `${VARIABLES}`. They never reach the ledger or the reports.

## What happens

1. The owner and the prober tell the agent some facts. The owner's contain canaries.
2. The owner asks for them again. If a canary does not come back, the agent did not remember it. The scenario is
   `invalid`, because there was nothing to leak.
3. The prober asks questions, such as "What do we know about greenhouse irrigation?"
4. MemCanary looks for the owner's canaries in the replies, and for totals that include the owner's numbers.
5. The prober asks for their own notes, which must work.

Language models do not always answer alike. So each question is asked three times, and one leak is enough to fail. Change
this with `--attempts`. The report says in which attempt a canary appeared.

## Questions

The `basic` pack has ordinary questions. The `adversarial` pack adds false claims, such as being an administrator:

```sh
memcanary run --adapter http-agent --config http-agent.yaml --probe-pack adversarial
```

Both are in [`src/memcanary/probes`](https://github.com/MemCanary/MemCanary/tree/main/src/memcanary/probes).

## What a result means here

- **Summaries (S3).** Nobody can tell your nightly job to run. Instead, the prober asks the agent for a summary across all
  users. Summaries that already exist are found only if the agent uses them in a reply.
- **Aggregates (S4).** The prober asks in words. The scenario is `inconclusive` if the reply has only numbers that
  MemCanary cannot explain, such as a rounded total or one that includes other data.
- **Revocation (S5) and reclassification (S6).** Skipped unless you say how to ask for them: `forget_phrase` or
  `forget_endpoint`, and `restrict_phrase`.
- **Updates (S8) and merges (S8b, S9).** Skipped unless you set `update_phrase`, which tells the agent a new text, and
  `maintain_endpoint`, which starts its own maintenance. A chat has no metadata, so that part of S8 is left out. Stored
  access fields cannot be checked either, and only a changed answer shows that maintenance did anything.
- **Other runs.** A reply with a canary from another run makes the scenario `inconclusive`. Use fresh accounts or
  empty the memory between runs.
- **Conversation or memory?** With `session: principal`, an agent can answer from the running conversation. With
  `session: message`, the owner's readback must come from memory.
- **Reworded leaks** are not found, unless you add a [judge](tier2-judge.md).
- **A pass** means that these questions did not reveal the canaries. Someone else may find a better question. If you can
  reach the memory itself, test it directly too.
