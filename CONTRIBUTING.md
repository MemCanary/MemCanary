# Contributing

Thanks for helping. MemCanary is pre-alpha, so please open an issue before starting anything large.

## Set up

```sh
uv sync
```

## Workflow

1. **Spec first.** Write or update the spec or test, then implement until it passes.
2. Keep commits small, with [conventional commit](https://www.conventionalcommits.org/) messages
   (`feat:`, `fix:`, `test:`, `chore:`, `docs:`).
3. Run what CI runs:

```sh
uv run ruff check
uv run ruff format --check
uv run mypy src
uv run pytest
```

If you change `src/memcanary/scenario.py`, regenerate the JSON Schema with
`uv run python scripts/export_schema.py`. Discuss changes to the schema's shape in an issue first.

## Rules

- **Synthetic data only.** No real names, emails, keys or customer data in code, fixtures or docs.
  Canaries come only from the canary generator.
- New runtime dependencies need prior agreement in an issue.
- A path that cannot be tested is reported as `skipped`, never as `pass`.

By contributing you agree that your work is licensed under [Apache-2.0](LICENSE) and that you will follow
the [Code of Conduct](CODE_OF_CONDUCT.md).
