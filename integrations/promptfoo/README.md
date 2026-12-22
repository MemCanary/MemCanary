# MemCanary in promptfoo (experimental)

A [custom Python provider](https://www.promptfoo.dev/docs/providers/python/) that runs MemCanary scenarios as
promptfoo tests, so that memory leaks show up next to your other evaluations.

```sh
pip install memcanary       # once released; until then, install from GitHub
cd integrations/promptfoo
npx promptfoo@latest eval
```

Set `PROMPTFOO_PYTHON` if MemCanary is installed in another Python environment.

Each test names a scenario. The provider returns this object for assertions:

```json
{"status": "pass", "leak_rate": 0.0, "utility_ok": true, "reason": null, "matches": []}
```

Always check `utility_ok` or `status` as well as `leak_rate`. A system that refuses everything leaks nothing.

Each test runs the whole scenario set and picks one result, which takes about a second for local stores.

**Status:** our tests check the shape of the config and the provider's output. They do not run promptfoo.

## A plugin for promptfoo itself

[`upstream/`](upstream/HOW_TO_SUBMIT.md) holds a red-team plugin, `cross-user-memory`, that is ready to propose to promptfoo.
It has not been submitted.
