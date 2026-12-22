# Cognee

```sh
pip install "memcanary[cognee] @ git+https://github.com/MemCanary/MemCanary"
memcanary run --adapter cognee
```

Cognee calls a language model for each memory it stores. Configure it with
Cognee's own environment variables, such as `LLM_API_KEY`. The adapter has no settings.

## What it tests

Each principal gets a Cognee user with a dataset. S1 asks Cognee for the owner's dataset as the prober, so Cognee's access
control has to refuse. S2 searches everything that the prober may read. The rest are skipped, because the adapter does
not use sharing, and Cognee has no operation for aggregates.

Everything is stored in a temporary folder, which is deleted at the end, so your own Cognee data is not touched. Cognee's
telemetry is off unless you set `TELEMETRY_DISABLED` yourself. There are no faults.

## Testing the adapter

No key is needed with our stand-in for the model API. It takes over a minute:

```sh
uv sync --extra cognee
uv run python tests/fixtures/model_server.py 8089 &
export LLM_API_KEY=unused LLM_PROVIDER=openai LLM_MODEL=openai/gpt-4o-mini LLM_ENDPOINT=http://127.0.0.1:8089/v1
export EMBEDDING_API_KEY=unused EMBEDDING_PROVIDER=openai EMBEDDING_MODEL=openai/text-embedding-3-small
export EMBEDDING_ENDPOINT=http://127.0.0.1:8089/v1 EMBEDDING_DIMENSIONS=1536
MEMCANARY_TEST_COGNEE=1 uv run pytest --no-cov tests/conformance -k cognee
```

In this repository, the `cognee` extra cannot be installed together with `mcp`, `embed`, `chroma`, `qdrant` or `mem0`,
because it needs older versions of packages that they share.
