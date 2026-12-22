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
| `sarif` | `false` | Writes a SARIF file. Its path is in the `sarif-file` output. |
| `junit-path` | | Where to write a JUnit report |
| `badge-path` | | Where to write a [badge](reports.md#badge) |
| `leaky` | `false` | Switches on every leak the adapter can simulate, to see the check fail |

The report appears in the job summary. The `exit-code` output has the code from the table below. The summary
quotes what the system returned, so test with synthetic data only.

### GitHub code scanning

With `sarif: true`, leaks can appear under *Security > Code scanning* and on pull requests. Uploading needs an extra
permission, so the Action leaves it to you:

```yaml
permissions:
  contents: read
  security-events: write

steps:
  - uses: actions/checkout@v7.0.1
  - uses: MemCanary/MemCanary@v0
    id: memcanary
    with:
      adapter: mcp
      config: memcanary-mapping.yaml
      sarif: true
  - uses: github/codeql-action/upload-sarif@v4
    if: always() && steps.memcanary.outputs.sarif-file
    with:
      sarif_file: ${{ steps.memcanary.outputs.sarif-file }}
      category: memcanary
```

An alert points to the scenario file, which for the bundled scenarios is not in your repository. It names the canaries and
probes, and does not quote what leaked. Private repositories need GitHub Code Security for this.

## GitLab

```yaml
memcanary:
  image: python:3.13
  script:
    - pip install "memcanary[mcp] @ git+https://github.com/MemCanary/MemCanary"
    - memcanary run --adapter mcp --config memcanary-mapping.yaml --save junit=memcanary.xml
  artifacts:
    when: always
    reports:
      junit: memcanary.xml
```

## Jenkins

```groovy
stage('Memory leakage') {
    steps {
        sh 'memcanary run --adapter mcp --config memcanary-mapping.yaml --save junit=memcanary.xml'
    }
    post {
        always { junit 'memcanary.xml' }
    }
}
```

In JUnit reports, leaks are failures. Scenarios that were not tested are skipped tests, with the reason.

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
memcanary run --adapter mcp --config memcanary-mapping.yaml --format md --save sarif=leaks.sarif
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
