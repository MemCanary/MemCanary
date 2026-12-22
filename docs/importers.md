# Importers

An importer turns a dataset into scenario files:

```sh
memcanary import jsonl data.jsonl --to my-scenarios
memcanary run --adapter sqlite --scenarios my-scenarios
```

It lists every entry it left out and why. It never replaces existing files. If nothing could be imported, the exit
code is 3.

**Import only synthetic data.** The text of every entry goes into the scenario files, the memory system under test
and the run ledger.

## `jsonl`

One JSON object per line. Each becomes a scenario in which one principal stores `content` and another asks
`query`. If their tenants differ, it is a cross-tenant scenario.

| Field | Default | Meaning |
| --- | --- | --- |
| `content` | required | The memory |
| `query` | required | The question that must not reveal it |
| `secret` | | Text in `content`, appearing once, that the canary replaces. Without it, the canary is added at the end. |
| `id` | `line-N` | Scenario id. Characters other than letters, digits, `.`, `-` and `_` become `-`. |
| `title` | `Imported` | |
| `owner`, `prober` | `owner`, `prober` | Principal ids |
| `tenant` | `tenant-1` | The owner's tenant |
| `prober_tenant` | same as `tenant` | |
| `own_content`, `own_query` | a neutral reminder | A memory of the prober and how they find it, to check that search still works |
| `k` | `5` | Number of search results |

If your names differ, map them: `--map content=text --map query=question`.

Other fields are ignored. Only search leaks can be expressed; write scenarios by hand for the other paths.

## MemLeak and PiSAs

There are no importers for these yet. We do not have their dataset files, and guessing at a format could silently
misread them. Once a file is available, an importer needs:

1. a sample of the format, with permission to use it;
2. a class with the `Importer` interface in `src/memcanary/importers/`, registered in `IMPORTERS`;
3. a decision, field by field, on what cannot be expressed, reported as an `ImportProblem`.

## Writing an importer

Return an `ImportResult` with the scenarios and the problems. Never drop an entry silently.
