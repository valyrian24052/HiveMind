# Contributing to HiveMind

Bug reports, documentation improvements and focused pull requests are welcome.
For a substantial change, open an issue describing the problem and proposed
behavior before starting implementation.

## Set up a checkout

Use Python 3.10 or later and Git. From the repository root:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[dev]" build
python -m pytest
```

On Windows, use `py -3 -m venv .venv` and `.venv\Scripts\Activate.ps1`.
The tests isolate project state and use fake assistant configurations. Do not
run `hm init` or `hm setup` against real projects as part of a test. Use
synthetic data and temporary directories for reproductions.

## Make a change

Keep pull requests focused on one problem. Explain what triggers the problem,
what changes for the user, and how you checked it. Add a regression test when
fixing a bug. Changes to assistant hooks, project isolation or data storage
should include tests for the relevant failure cases.

Run the affected tests while developing, then the full suite before submitting:

```sh
python -m pytest
python -m build
```

Source is under `src/hivemind/`; CLI subcommands are in `commands/`, and
self-contained dashboard assets are in `dashboard/assets/`. Preserve LF line
endings for shell scripts and CRLF for Windows batch files, as specified in
`.gitattributes`. Retain the existing license notices.

## Reports and privacy

For ordinary bugs, include the HiveMind version, operating system, Python
version, reproduction steps and expected behavior. Remove usernames, email
addresses, local paths, project memory, tokens and private repository details
from logs and screenshots before posting them.

Report vulnerabilities using the private process in [SECURITY.md](SECURITY.md).
Do not attach real `.hivemind/` folders, assistant transcripts or original
workstation archives to issues or pull requests.

Check the author name and email attached to your commits if you prefer to use
your hosting account's private commit address.

## Release work

See [docs/RELEASING.md](docs/RELEASING.md) for package checks and the publication
checklist. Opening a pull request does not publish a package or create a release.
