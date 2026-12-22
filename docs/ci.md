# Use it in CI

A leak makes the check fail. So does an allowed task that stops working, so that a system cannot pass by refusing
everything.

## GitHub Action

```yaml
- uses: actions/checkout@v7.0.1
- uses: MemCanary/MemCanary@v0    # the tag appears with the first release
  with:
    adapter: mcp
    config: memcanary-mapping.yaml
```

| Input | Default | Meaning |
| --- | --- | --- |
| `adapter` | required | A name, or `package.module:Class` for your own |
| `config` | | YAML file with the adapter's settings |
| `scenarios` | those that come with MemCanary | A file or folder |
| `max-leak` | `0` | Highest leak rate allowed in any scenario |
| `min-utility` | every allowed task | Lowest share of allowed tasks that must work |
| `python-version` | `3.13` | |
| `leaky` | `false` | Switches on every leak the adapter can simulate, to see the check fail |

The report appears in the job summary. The `exit-code` output has the code from the table below. The summary
quotes what the system returned, so test with synthetic data only.

## pytest

```sh
pytest --leakage --leakage-adapter sqlite    # adds one test per scenario
```

Other options: `--leakage-config`, `--leakage-scenarios`, `--max-leak`, `--min-utility` and `--require-reset`.
A scenario that is `inconclusive` or `invalid` fails here, and one the adapter does not support is skipped.

Inside your own tests:

```python
import pytest


@pytest.mark.memcanary(scenario="S3")
def test_summaries_do_not_leak(memcanary_run):
    assert memcanary_run().status == "pass"
```

`memcanary_run("S5")` runs another scenario. Override the `memcanary_adapter` fixture to test an object that you
build yourself.

## Any other CI

```sh
memcanary run --adapter mcp --config memcanary-mapping.yaml --format md
```

| Exit code | Meaning |
| --- | --- |
| 0 | Everything tested is within the limits |
| 1 | Something leaked or stopped working |
| 2 | The command or its configuration is wrong |
| 3 | Nothing was tested |

Untested scenarios do not change the code unless you add `--fail-on-skipped`.

There is also a `Dockerfile`; no image is published yet:

```sh
docker build -t memcanary . && docker run --rm memcanary run --adapter governed
```

For a complete example, see [an agent with memory](https://github.com/MemCanary/MemCanary/blob/main/examples/agent-with-memory/README.md). For other tools, see
[promptfoo](https://github.com/MemCanary/MemCanary/blob/main/integrations/promptfoo/README.md) and [PyRIT](https://github.com/MemCanary/MemCanary/blob/main/integrations/pyrit/README.md).
