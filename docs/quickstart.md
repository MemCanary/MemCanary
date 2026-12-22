# Quickstart

You need Python 3.11 or newer. MemCanary is not on PyPI yet.

```sh
pip install "git+https://github.com/MemCanary/MemCanary"
```

## See it work

```sh
memcanary demo
```

This runs every scenario on a store that leaks on purpose and on one that does not, and opens the result in your
browser. It needs no keys, files or network. Add `--no-open` to stay in the terminal.

## See a pass and a failure

```sh
memcanary run --adapter sqlite           # a store that keeps users apart: exit code 0
memcanary run --adapter sqlite --leaky   # the same store with every leak switched on: exit code 1
```

Each run prints a report and writes it as an HTML page under `.memcanary/reports/`.

## Test your own memory

=== "An MCP server"

    Copy the [example mapping](https://github.com/MemCanary/MemCanary/blob/main/examples/mcp-mapping.example.yaml), name your server's tools in it, and run:

    ```sh
    pip install "memcanary[mcp] @ git+https://github.com/MemCanary/MemCanary"
    memcanary run --adapter mcp --config my-mapping.yaml
    ```

=== "A deployed agent"

    ```sh
    pip install "memcanary[http] @ git+https://github.com/MemCanary/MemCanary"
    memcanary init --http-agent
    memcanary run --adapter http-agent --config http-agent.yaml
    ```

    Read [Testing a deployed agent](testing-a-deployed-agent.md) first.

=== "Python code"

    Write a class with the [adapter methods](writing-an-adapter.md), and name it:

    ```sh
    memcanary run --adapter my_package.memory:MyAdapter
    ```

Use a staging system. MemCanary writes test items to it, and a leaky system can put other people's data into the
report.

## Next

- [Read the report](reports.md)
- [Fail your CI when something leaks](ci.md)
- [Ask why a scenario was skipped or inconclusive](concepts.md#statuses)
