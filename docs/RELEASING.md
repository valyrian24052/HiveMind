# Preparing a release

Run these checks from a clean checkout of the intended release commit. Building
packages and running tests does not publish anything.

## Validate the source

1. Confirm the version in `pyproject.toml` matches
   `src/hivemind/__init__.py`, and review `CHANGELOG.md`.
2. Review `git status --short` and `git diff --cached` before committing.
   Exclude local memory, assistant settings, credentials, reports, imported
   ZIPs, installer bundles and unrelated files. `.gitignore` does not protect
   files already tracked by Git.
3. Scan the release source and Git history for personal information, company
   names, real workstation paths, credentials and private project content.
   Test fixtures must use synthetic data. Do not remove license or copyright
   notices during cleanup.
4. Check commit author and committer metadata with `git log --format=fuller`.
   A privacy change to old commits requires coordinated history rewriting;
   changing a file or `.gitignore` does not change that metadata.
5. Install in a virtual environment and validate:

   ```sh
   python -m pip install -e ".[dev]" build
   python -m pip check
   python -m pytest
   python -m build
   ```

The test suite includes platform-specific checks. Validate Windows, macOS and
Linux before claiming support for a release across all three.

## Inspect the packages

The wheel should contain the `hivemind` Python package, dashboard assets,
entry points, metadata and the MIT license. The source distribution should
also contain tests, documentation and the three installer scripts.

Inspect both archives, including the README embedded in package metadata.
Check that no `.hivemind/`, `.env`, `.venv`, original ZIP, local report, wheel
bundle or build output has slipped in. Build from the source distribution as
well as from the checkout: an incomplete source package can build locally
while failing for someone else.

Install the new wheel in a fresh environment and check `hm --version`,
`hm --help` and `hm init --dry-run` in an empty temporary project. If testing
installation without internet, use a newly built folder of dependency wheels
for the target operating system and Python version. The original imported
installer is not a sanitized release artifact.

## Publish deliberately

- Check that the release contents are authorized for redistribution and retain
  their license notices.
- Confirm repository visibility, the reporting route in `SECURITY.md`, and the
  release notes. Enable private vulnerability reporting on the hosting service
  before pointing users to it.
- Commit the reviewed source, tag the intended version, and publish only the
  newly checked artifacts. Uploading to a package index is a separate action;
  use the distribution name `hivemind-memory`.
- Do not reuse unreviewed imports from `Release/`, `HiveMind-setup/` or the
  original source ZIP. Those files remain local and may contain old metadata.
