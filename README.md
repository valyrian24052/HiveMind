# HiveMind

**Project memory for AI coding assistants.**

HiveMind keeps a project's decisions, bugs, fixes, notes and code map alongside
its source. It gives your assistant context at the next session and a history
of what went wrong before it edits a file.

It integrates with **Claude Code** and **Codex**, with an `hm` command-line tool
and a local browser dashboard for people. Memory is stored as files in each
project's `.hivemind/` folder and stays out of Git by default.

## What it does

- **Remembers the work:** record issues, attempted fixes, decisions and notes;
  get a short brief when the next session starts.
- **Maps the code:** find definitions, imports and what depends on a symbol.
  Python is parsed with its AST; JavaScript and TypeScript use pattern matching.
- **Checks before edits:** show an assistant the file's previous problems and
  fixes through hooks and MCP tools.
- **Keeps projects separate:** normal memory tools work with one project per
  session. Reading another project's memory is a separate permissioned action
  in Claude Code.
- **Makes memory editable:** search, review, correct, export or forget records
  through the CLI or dashboard.

## Install

You need **Python 3.10 or later** and Git. Install Claude Code or Codex separately
if you want assistant integration. HiveMind does not need an API key of its own.
On Windows, use a Python installation from python.org rather than the Microsoft
Store alias.

Clone this repository, or download and extract its source archive:

```sh
git clone https://github.com/valyrian24052/HiveMind.git
cd HiveMind
```

**macOS / Linux**

```sh
sh scripts/install.sh
```

**Windows**

Double-click `scripts\install.cmd`, or run this from the repository folder:

```powershell
py -3 scripts\install.py
```

The installer creates a dedicated Python environment, adds `hm` to your PATH
and asks whether to connect Claude Code, Codex or both. It may update those
assistants' user settings and install hooks. Open a new terminal if prompted.
See [Security and data handling](SECURITY.md) for the files it changes.

These instructions install from this source checkout. The Python distribution
is named `hivemind-memory`; the import package is `hivemind`.

## Use it in a project

Go to the project you want HiveMind to remember, preview the setup, then apply it:

```sh
cd path/to/your-project
hm init --dry-run
hm init
```

`hm init` creates `.hivemind/`, seeds a project description and code map, and
configures the selected assistant. It installs Git hooks by default; use
`--no-hooks` to skip them. It also brings Claude Code's existing project notes
into `.hivemind/claude-memory/` and configures that memory location, unless you
choose to disable that integration.

Paste the first-session message printed by `hm init` into your assistant. The
assistant checks the project description and finishes the setup. In Codex,
start with the HiveMind `start_session` tool as the message requests.

```sh
hm note "The API uses UTC timestamps throughout."
hm decision "Use SQLite for the local event index."
hm search "timestamps"
hm map --find append_event
hm dashboard
```

`hm dashboard` opens the dashboard on `127.0.0.1:8787` until you press Ctrl+C.
Use `hm dashboard --simple` for the view in plain language, or
`hm dashboard --no-open` to start it without opening a browser.

The [setup guide](docs/SETUP.md) covers the first-session checklist, assistant
settings, updates and uninstalling.

## Everyday commands

Run these from your project's folder:

| Command | Purpose |
| --- | --- |
| `hm check` | Check the project's setup and suggested next steps |
| `hm show` | Read the memory summary |
| `hm log "..."` | Record a problem |
| `hm attempt "..." --failed` | Record a failed attempt |
| `hm fix "..."` | Record a fix |
| `hm note "..."` / `hm decision "..."` | Save a note or decision |
| `hm search "words"` | Search memory; add `--semantic` for similar wording |
| `hm plan` | Read the plan; `hm plan "..."` adds an idea |
| `hm map` | Browse the code map; `--find` locates a symbol, `--uses` finds dependencies |
| `hm review` | Find repeated, conflicting or stale memory |
| `hm edit <id> --summary "..."` | Correct a record |
| `hm forget <id>` | Permanently remove a record and its derived copies |
| `hm export --format md` | Export memory as Markdown; JSON is also supported |
| `hm hooks status` | Inspect assistant hooks |
| `hm setup` | Connect assistants or refresh their setup |

`hm --help` lists all commands; `hm <command> --help` lists their options.

## Your data and the limits

Project memory is local by default. `hm init --share` opts selected memory files
into Git; review them before committing. Raw event logs and Claude Code's
memory remain ignored. Your home directory also holds settings, a project
registry and session state. Conversations outside projects can use shared
scratch memory and Claude Code notes under `~/.hivemind/`.

HiveMind's runtime makes no outbound network requests or telemetry calls. The
dashboard listens on loopback. Installation can download Python dependencies,
and your AI assistant sends the context it reads to its own provider.

**HiveMind is not a file-access sandbox.** An assistant's other tools, or a
program running as you, can still read files your operating system allows.
The `read_across` tool lets Claude Code read another project's memory after a
permission prompt. Secret redaction catches known patterns, not every secret
or piece of personal information. Avoid recording sensitive data and review
exports before sharing them.

See [SECURITY.md](SECURITY.md) for storage locations, configuration changes,
known gaps and private vulnerability reporting.

## Update or remove

Close your assistants, update this checkout, and rerun the installer to update.

- `hm setup --remove` disconnects assistant integration and keeps project memory.
- Run the installer with `--uninstall` to remove the installation; memory is kept.
- `hm init --undo` in a project disconnects it **and deletes its memory**.

## Development

Use a virtual environment for an editable install:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[dev]" build
python -m pytest
python -m build
```

On Windows, create it with `py -3 -m venv .venv` and activate it with
`.venv\Scripts\Activate.ps1`, then run the same `python -m ...` commands.

The package installs three commands: `hm`, `hm-mcp` and `hm-edit-hook`. Source
lives in `src/hivemind/`, dashboard assets in `src/hivemind/dashboard/assets/`,
and tests in `tests/`. Running `hm setup` from this environment connects your
assistants to the editable checkout.

Read [CONTRIBUTING.md](CONTRIBUTING.md) for development guidance,
[CHANGELOG.md](CHANGELOG.md) for changes, and the
[release checklist](docs/RELEASING.md) for preparing a distribution.

## License

[MIT](LICENSE). Keep the existing copyright and license notices when
redistributing the source or a modified version.
