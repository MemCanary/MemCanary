# Releasing

[`release.yml`](.github/workflows/release.yml) runs when a tag `v*` is pushed. It checks that the tag matches the version,
runs the tests, builds, and publishes to PyPI with
[Trusted Publishing](https://docs.pypi.org/trusted-publishers/). There is no API token, in the repository or in its secrets.

## Once, before the first release

1. Make the repository public. The README on PyPI loads its images and links from there.
2. On GitHub, open **Settings > Environments** and create the environment `pypi`. Adding yourself as a required reviewer
   makes every upload wait for your approval.
3. Sign in to PyPI, with two-factor authentication switched on, and open
   [Publishing](https://pypi.org/manage/account/publishing/). Under "Add a new pending publisher", choose GitHub and enter:

   | Field | Value |
   | --- | --- |
   | PyPI Project Name | `memcanary` |
   | Owner | `MemCanary` |
   | Repository name | `MemCanary` |
   | Workflow name | `release.yml` |
   | Environment name | `pypi` |

A pending publisher does not reserve the name. Until the first upload, someone else can still take it.

## Each release

1. Set `version` in `pyproject.toml` and `CITATION.cff`, and run `uv lock`.
2. Add the version and today's date to `CHANGELOG.md`.
3. Check the package:

   ```sh
   uv run --no-project --with build python -m build
   uvx twine check --strict dist/*
   ```

4. Merge to `main` and wait for CI.
5. Tag that commit and push the tag:

   ```sh
   git switch main && git pull
   git tag v0.1.0
   git push origin v0.1.0
   ```

6. Watch the run with `gh run watch`, and approve it if the environment asks for a reviewer.
7. Check the upload in a new environment: `uvx memcanary@0.1.0 demo --no-open`.
8. Create the GitHub release from the tag.

A version can be uploaded to PyPI only once. If a release is broken, yank it there and publish the next version.
