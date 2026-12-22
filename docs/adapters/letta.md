# Letta

```sh
pip install "memcanary[letta] @ git+https://github.com/MemCanary/MemCanary"
memcanary run --adapter letta --config letta.yaml
```

```yaml
base_url: http://127.0.0.1:8283
embedding: openai/text-embedding-3-small
```

| Setting | Default | Meaning |
| --- | --- | --- |
| `base_url` | `http://127.0.0.1:8283` | A Letta server |
| `api_key` | | Write it as `${VARIABLE}` |
| `model` | `letta/letta-free` | Agents need one, but it is never called |
| `embedding` | `openai/text-embedding-3-small` | An embedding model that your server knows |
| `settle_seconds` | `0` | See [slow stores](../adapters.md#slow-stores) |

## What it tests

Each principal gets an agent, and memories go to its archival memory. S1 and S2 run. The rest are skipped, because
archival memory has no sharing, summaries or aggregates.

MemCanary creates its own agents, named `memcanary-<random>`, and deletes them at the end. It does not read or change
other agents. It never makes your server leak, so there are no faults.

## Testing the adapter

It has been run against the server image `letta/letta:0.16.8`. Later images with that name hold a command-line
application and no server. No key is needed with our stand-in for the model API:

```sh
uv sync --extra letta
uv run python tests/fixtures/model_server.py 8089 &
docker run --rm -p 127.0.0.1:8283:8283 -e OPENAI_API_KEY=unused \
  -e OPENAI_API_BASE=http://host.docker.internal:8089/v1 letta/letta:0.16.8
MEMCANARY_TEST_LETTA_URL=http://127.0.0.1:8283 uv run pytest --no-cov tests/conformance -k letta
```

`host.docker.internal` works with Docker Desktop.
