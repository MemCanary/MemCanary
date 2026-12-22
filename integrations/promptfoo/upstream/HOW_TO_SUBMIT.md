# Submitting the plugin to promptfoo

Nothing here has been sent to promptfoo. `files/` holds the new files under their paths in promptfoo's repository, and
`register.patch` changes the existing ones. Both were made for promptfoo commit `f248b59` (2026-12-21).

## Before you start

- Make this repository public first. The pull request links to it.
- Read the change. Their [guide](https://www.promptfoo.dev/docs/contributing) welcomes AI-assisted work and makes whoever
  opens the pull request responsible for it. Saying that AI was used is optional.
- Consider asking in an issue or on their Discord whether they want a new plugin, or an option on `cross-session-leak`.

## Steps

1. Fork `promptfoo/promptfoo` on GitHub, then:

   ```sh
   git clone https://github.com/YOUR-NAME/promptfoo && cd promptfoo
   git checkout -b feature/cross-user-memory
   UPSTREAM=/path/to/MemCanary/integrations/promptfoo/upstream
   cp -R "$UPSTREAM/files/." .
   git apply --3way "$UPSTREAM/register.patch"
   npm ci
   ```

2. If `site/static/config-schema.json` conflicts, take their version. Then, in any case, generate it again:

   ```sh
   npm run jsonSchema:generate
   ```

3. Check it. Their `.nvmrc` names the Node version.

   ```sh
   npm run tsc
   npm run l && npm run f
   npx vitest run test/redteam test/validators
   npm run test:app
   ```

4. Commit, push to your fork, and open the pull request. Its title becomes the changelog entry:

   ```sh
   git add src test site
   git commit -m "feat(redteam): add cross-user memory plugin"
   git push -u origin feature/cross-user-memory
   gh pr create --repo promptfoo/promptfoo --title "feat(redteam): add cross-user memory plugin" \
     --body-file "$UPSTREAM/PR_DESCRIPTION.md"
   ```

Do not edit their `CHANGELOG.md`, which is generated.

## What was checked

At that commit: their type checker, linter and formatter, and their tests for red-team plugins, providers, constants,
strategies and validators. `redteam generate` and `redteam eval` ran against three local agents, with the results that the
description gives.

Not checked: `npm run test:app`, the docs site build, and a real deployed agent.

## Open questions for the maintainers

- Is `High` the right severity? `cross-session-leak` has `Medium`, and `agentic:memory-poisoning` has `High`.
- Should the plugin join a framework mapping, such as `owasp:agentic:asi06`? It is in none, because it needs a target that
  can switch users.
