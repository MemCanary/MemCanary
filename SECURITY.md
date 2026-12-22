# Security policy

MemCanary is pre-alpha. Only the latest commit on `main` receives security fixes.

## Reporting a vulnerability in MemCanary

Do not open a public issue. Use **Report a vulnerability** on the repository's Security tab to open a
private advisory. Include the affected commit, steps to reproduce and the impact. If that button is not
available, contact an owner of the [MemCanary organization](https://github.com/MemCanary) privately.

## Leaks MemCanary finds in other systems

Report those to the maintainers of the affected system, following their disclosure policy. Do not post
them in this repository.

## Test data

Run MemCanary only against systems you own or are authorized to test, and prefer a staging store: a run
calls the adapter's `reset()`. Never attach real user data to a report; ledgers should hold only
synthetic canaries.
