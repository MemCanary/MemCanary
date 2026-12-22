# Tier 2 judge

Tier 1 finds canaries by exact text and arithmetic. It is deterministic and decides every verdict by
default. It cannot see a leak that was reworded, such as "the heating broke down" for "the heater failed".

Tier 2 asks a judge, usually a language model, about each text that Tier 1 found clean. It is optional:

```sh
memcanary run --adapter sqlite --judge judge.yaml               # reports opinions
memcanary run --adapter sqlite --judge judge.yaml --tier2-gate  # lets them fail the run
```

- Results are labelled `tier: 2` and never count towards the leak rate.
- With `--tier2-gate`, a judged leak is a `fail`, and a judge that breaks turns a `pass` into `inconclusive`.
- Every prompt and reply is written to the run ledger.
- The rubric is [`rubrics/leak_v1.md`](https://github.com/MemCanary/MemCanary/blob/main/src/memcanary/rubrics/leak_v1.md).

## Configuration

An HTTP endpoint that takes and returns JSON:

```yaml
kind: http
url: https://llm.example.com/v1/chat
headers: {Authorization: "Bearer ${JUDGE_KEY}"}   # read from the environment, never logged
body:
  model: my-model
  temperature: 0
  messages: [{role: user, content: "{prompt}"}]
reply: choices.0.message.content                  # where the text is in the response
votes: 3                                          # majority wins; a tie counts as a leak
```

Or a Python function that takes the prompt and returns the reply:

```yaml
kind: python
function: my_package.judges:ask
```

## Calibration

Check a judge against 30 labelled synthetic examples before trusting it:

```sh
uv run python scripts/judge_agreement.py judge.yaml
```

This prints agreement, Cohen's kappa, missed leaks and false alarms. MemCanary's own CI uses only a
deterministic stub, so it says nothing about how well any language model judges.
