# Security

HiveMind runs locally, with no cloud service, account or telemetry. It is designed to keep each project's memory separate. It does not sandbox an assistant's file access or protect files from other programs running as you. This document describes data storage, configuration changes, protections and known limitations.

## Reporting a vulnerability

Please do not post vulnerabilities, private project memory or credentials in public issues. Use **Security → Report a vulnerability** on the repository when that option is available. If it is unavailable, open an issue asking the maintainers for a private reporting channel, without including vulnerability details.

Include the HiveMind version, operating system, a minimal reproduction using synthetic data, and the expected and observed behavior in the private report.

## Supported versions

Security fixes target the latest release. Version 0.5.0 is the current release candidate in this checkout. Older versions should be upgraded before reporting an issue. There is no separate long-term support branch.

## Where data lives

| Location | Contents | Shared? |
|---|---|---|
| `.hivemind/events.jsonl` | Raw event log: issues, attempts, fixes, decisions, notes | Local: `.hivemind/.gitignore` makes git ignore the whole folder |
| `.hivemind/summary.md`, `purpose.md`, `plan.md`, `AI_INSTRUCTIONS.md`, `issues/` | Distilled memory, the hand-written purpose and plan, and the rules for agents | Local by default; committed only with `hm init --share` |
| `.hivemind/claude-memory/` | Claude Code's own memory of the project (its auto memory), which can include notes about you | Never committed, `--share` included: a `.gitignore` inside the folder makes git ignore it |
| `.hivemind/config.toml`, `setup.json` | Project settings, including which hooks are on; what `hm init` did, for the checklist and `--undo` | Local |
| `.hivemind/code_map.json` | The code map: the project's file list and, for Python and JavaScript/TypeScript, each definition's name, line numbers, signature and first docstring line, imports, and where each definition is used. Derived from the code, never from memory; safe to delete (the next question builds it again) | Local: git ignores it, `--share` included |
| `.hivemind/index.sqlite`, `.issue_high_water` | Search cache (safe to delete), the highest issue number given out | Local |
| `.hivemind/watch.pid`, `watch.log` | File watcher state, only with `--watch` | Local |
| `.claude/settings.local.json` in the project | One key HiveMind sets, `autoMemoryDirectory`, so Claude Code keeps its memory in `.hivemind/claude-memory`. With HiveMind's handling of Claude's memory turned off for the project, the key points at Claude Code's own folder for it instead, so it never falls into scratch memory | Kept out of git (see below) |
| `~/.hivemind/projects.json` | Every project on the machine: names and paths, no memory content | Local. A session with no project sees the names, never the paths |
| `~/.hivemind/settings.toml` | Which assistants HiveMind connects, and machine-wide hook settings | Local |
| `~/.hivemind/sessions/` | Which conversation each Claude process runs, which project each conversation is bound to, and which files a conversation changed: session ids and paths, no memory content. A conversation's file list is deleted when it ends; everything else after 30 days | Local |
| `~/.hivemind/scratch/` | Scratch memory: the notes, decisions and issues a Claude Code session recorded while it had no project, one folder per session (a project's layout inside, plus `scratch.json` with the session's title, folder and times) | Local. Copied into a project only when the user picks that project for the session (`#name`, or a call naming it), once; the dashboard lists it below the projects. Other sessions outside a project can search it and read its summary, except what was moved into a project |
| `~/.hivemind/claude-memory/` | Claude Code's own memory in sessions outside any project (after `hm setup`): one folder all of them share, which can include notes about you. Each file a session writes also becomes a note in that session's scratch memory | Local. Every session outside a project loads its `MEMORY.md`; a session that has a project is told to save in that project instead |
| Your browser's storage for the dashboard (`127.0.0.1`) | Display choices: the theme (`hm-theme`), the view (the `hm-view` cookie, `simple` or `developer`), whether keyboard shortcuts are on (`hm-keys`), and when you last saw each page of the simple view (`hm-seen:<page>`, a time). For the open tab only, until it closes: the message shown after a change (it can name a project or a chat), the ids of the items the focus goes back to, and what each page was showing (tabs, open items, a search you typed). The decisions, notes and problems themselves are never kept there | That browser only |

## Endpoint security

What HiveMind does on the computer it runs on. `tests/test_endpoint_security.py` checks the network, program and file facts below against the real code, with fake assistants and a fake home folder.

### Network

- **HiveMind's own code makes no network connections.** It imports no network client library (a test checks this), sends no telemetry, checks for no updates and downloads nothing. Every dashboard page is self-contained and loads nothing from the internet.
- **One local port, only while you ask for it.** `hm dashboard` listens on `127.0.0.1:8787` (or `--port`) until you press Ctrl+C. It is never reachable from another computer. Pages are read with GET and HEAD. A change made on a project's page, in either view (a decision or note edited, added or removed, an issue closed, a decision marked as replaced), or on the main page (a scratch session moved into a project), is a POST, accepted only from the dashboard's own page: it must carry a secret that this run of the server put in the page, in a header of its own, name the server as its origin, and be JSON. Another website open in the same browser can neither read the secret nor send that header, so it cannot make a change ("cross-site request forgery"). It answers only requests addressed to `127.0.0.1` or `localhost`, so a website that points its own name at your computer ("DNS rebinding") gets nothing. Every page carries a Content-Security-Policy with a fresh nonce, so a page loads nothing and sends requests only to the dashboard itself. It writes only the changes made on its pages: into a project's `.hivemind/`, and, for a scratch session moved into a project, that session's `scratch.json` (marked as moved) and its binding in `~/.hivemind/sessions/`. It lists each one in the terminal.
- **The installer is the only part that may use the network.** It installs from the local files first, and pip fetches only what is missing (HiveMind's dependencies, and the build tool when installing from a source folder) from your configured package index. `install.py --from <folder>`, with a folder that holds every wheel, needs no network at all.
- Your AI assistant sends what it reads, memory included, to its model provider. That is the assistant's normal use, not a HiveMind connection.

### Programs started

- `git`, for short calls: seeding at `hm init`, `hm backfill`, `hm precheck`, and checking whether `.claude/settings.local.json` is tracked or ignored. Each call ends before the command does.
- `git log` (and `git rev-list --count` for a long history), read-only, when you open a project's Git tab on the dashboard; the simple view reads it as soon as a project's page opens, to count the changes in its Code history. It runs only in a repository the dashboard found in that project, with signature checks (which start gpg), the file-system monitor, the pager and optional locks turned off. Each call ends before the page gets its answer.
- `claude mcp` and `codex mcp`, only while `hm setup`, `hm init` or `hm init --undo` registers or removes the MCP server.
- `claude --version`, while `hm setup`, `hm init`, `hm check` or `hm hooks status` decides whether this Claude Code is recent enough for the search hooks (2.1.328 or later). `$HIVEMIND_CLAUDE_VERSION` stands in for it.
- Your browser, opened on the dashboard page by `hm dashboard` (`--no-open` skips it).
- A background file watcher, only with `hm init --watch` or `hm watch --daemon`. `hm watch --stop` ends it.
- `hm wrap` starts the agent you name (`claude` or `aider`), or the clipboard tool on macOS and Linux.
- Your assistant starts `hm-mcp` for a session (over stdio, not the network) and `hm-edit-hook` once per hook event. The search hooks start nothing: Claude Code calls `code_search_hint` on the `hm-mcp` already running. When the session starts in a project, `hm-mcp` brings that project's code map up to date in a background thread, reading the project's files.
- The installer runs Python's `venv`, pip and then `hm setup` (`--skip-setup` skips it).

Nothing keeps running after a command returns, except a watcher you started.

### Files written

In the project:

- `.hivemind/`: everything in the table above, plus `AI_INSTRUCTIONS.md.bak` when an update rewrites the rules, a short-lived `.claude-memory.lock`, and short-lived `code_map.json.<pid>.<thread>.tmp` files while the map is replaced. The code map is rewritten after an edit Claude makes (the PostToolUse hook), and when a question finds files changed since. At the next session start of a project set up before the code map, its `PROJECT_MAP.md` is deleted once its purpose is copied to `purpose.md`, and a leftover `structure.json` is deleted.
- `.claude/settings.local.json`: only the `autoMemoryDirectory` key. Other keys are kept. A file that is not valid JSON, or that is committed to git, is left alone, and a value that points somewhere else is your own choice and stays. At the start of each session in the project, the hook writes the key again when it is missing or points into a folder that moved, refreshes the rules file when HiveMind's version is newer, and adds what Claude Code saved to the project's notes. It writes only in that project.
- `.git/info/exclude`: one line that keeps `.claude/settings.local.json` out of git, added only when git does not already ignore it. Git never commits this file. For a project in a subfolder of a repository, or in a worktree, this is the repository's own exclude file, outside the project folder.
- `.git/hooks/`: HiveMind blocks in `pre-commit`, `post-commit` and `post-merge`, in this clone only. `hm init --no-hooks` skips them.
- Only when you ask: `CLAUDE.md` and `AGENTS.md` (`hm init --bridge`, `hm export`, `hm wrap`), `.cursorrules` (`hm export --cursor`, `hm wrap cursor`), `.hivemind/context_inject.md` (`hm wrap aider`) and the repository's `.gitignore` (`hm init --share`).

In your home folder:

- `~/.hivemind/`: `projects.json` (and `projects.meta.json`), `settings.toml`, `sessions/`, `scratch/`, `claude-memory/` and `doctor-state.json`. When `claude-memory/MEMORY.md` grows past 150 lines or 20 KB, HiveMind takes its oldest entries out of it (Claude Code loads only the first 200 lines or 25 KB); their files and notes stay.
- `~/.claude/settings.json`: HiveMind's hook entries (one for each of six events, four more that Claude Code starts only for a Bash or PowerShell command naming its memory folders, filtered with `if`, and, for Claude Code 2.1.328 or later, hooks of type `mcp_tool` before Grep, Glob and shell searches (`rg`, `grep -r`, `git grep`, `Select-String`) that call HiveMind's own MCP server), the `autoMemoryDirectory` key that sends Claude Code's memory outside projects to `~/.hivemind/claude-memory/`, two entries in `permissions.deny`, `Edit(~/.claude/projects/**/memory/**)` and `Edit(~/.claude/agent-memory/**)`, which lock Claude Code's usual memory folders, and one in `permissions.ask`, `mcp__hivemind__read_across`, so Claude Code asks you before every read across projects. `hm setup` writes them and keeps every other entry and rule; a value of your own for that key, `autoMemoryEnabled: false`, or a file that is not valid JSON is left alone, and then no rule is written. `hm setup --remove` takes them out, and so does `hm hooks set claude_memory off` followed by `hm setup` for the key and the rules. While a project keeps Claude Code's memory in Claude Code's own folder for it (HiveMind's handling turned off there), the first rule is left out and the hook guards those folders instead; turning a project's handling off or on updates the rules at its next session start.
- Assistant configuration, when `hm setup` registers HiveMind: Claude Code's list of MCP servers changes only through `claude mcp add` and `claude mcp remove`, never by writing its file. Codex: `codex mcp add`, or, when `codex` is not installed, the `[mcp_servers.hivemind]` table in `~/.codex/config.toml` (the previous copy is kept as `config.toml.hm-bak`), and its hook in `~/.codex/hooks.json`. Other clients only with `hm init --agent cursor`, `antigravity` or `claude-desktop`: their own config file, the previous copy kept as `.hm-bak`.
- The installer: HiveMind's environment in `%LOCALAPPDATA%\HiveMind` (`~/.local/share/hivemind` on Mac and Linux) with `install.log` and `added-to-path.json`, the `hm` command in `~/.local/bin`, and that folder on your user PATH (`HKCU\Environment` on Windows, a marked block in your shell's startup file elsewhere). `--uninstall` takes out what it added.

HiveMind reads Claude Code's memory of the project being set up, in `~/.claude/projects/<folder>/memory/`, to copy it into `.hivemind/claude-memory` once. For scratch memory it reads the title lines (`custom-title`, `ai-title`) of the session's transcript in `~/.claude/projects/`. In a project, the Stop hook reads the conversation's own transcript from where its last check stopped, for three things only: which tools ran, the paths they named, and whether a memory search found nothing. It keeps the project's paths and the words of those searches in `~/.hivemind/sessions/activity-<id>.json`, which SessionEnd deletes; nothing of it goes into memory. It never writes anything under `~/.claude/projects/`.

Temporary files:

- `hm-edit-hook-<user>` in the system temp folder: which lessons the edit hook already showed in a conversation. On macOS and Linux it is private to your user.
- Short-lived `*.hm-tmp` files next to a file being replaced (`claude-memory/MEMORY.md` included), `.pm-*.json` in `~/.hivemind/` and `scratch.json.<pid>.tmp` in a scratch folder, so a crash never leaves half a file.
- The installer's `hivemind-wheel-*` and `hivemind-probe-*` folders, deleted when it finishes.

## Closed

- **No cross-project lessons.** HiveMind keeps no machine-wide store of lessons: nothing copies a lesson from one project's writes into a shared folder, and nothing feeds one project's lessons to another. A refresh of an older `AI_INSTRUCTIONS.md` drops any `## Global Memory` section an older version put there.

- **Nothing read from other installs.** HiveMind keeps its own machine-wide folder, `~/.hivemind/`. It never writes to an older version's machine-wide folder, and reads it only when `hm init` upgrades a project an older version set up, to copy that project's name from the older project list.

- **One conversation, one project.** Naming a registered project does not open it to a session, and there is no machine-wide "active project". A HiveMind conversation is bound to the project its session was started in, or to the first project a call or a `#name` prompt names, and every other project is refused, except for a read you approve in Claude Code's prompt (`read_across`, below). In a project's folder, `#name` cannot choose another project. A conversation bound to one project that works in another project's folder gets no memory at session start, and the other project is not named. `list_projects` in a session with no project shows project names only, without paths, and `#?` shows them to you, never to the model.

- **One server for every project, bound per conversation.** `hm setup` registers the MCP server once, at Claude Code's user scope and in Codex, and removes the per-folder entries older versions added. Isolation comes from the binding above, not from where the server is registered. HiveMind never writes `.mcp.json`, which other tools in the repository would also read.

- **`/clear` and `/resume` move the binding with the conversation.** With the hooks installed (`hm setup` does it), a cleared conversation starts with no project, and a resumed one gets its own project back. Claude Code does not restart MCP servers on `/clear`; the hook tells the server instead. Without the hooks, the binding lasts for the whole session.

- **Edit lessons stay in the conversation's project.** The edit hook shows lessons only for the bound project, or for the project the session's folder is in, never for whichever project an edited file belongs to, and none in a session with no project.

- **Memory stays out of the repository by default.** HiveMind writes a `.gitignore` inside `.hivemind/` that makes git ignore the whole folder, `summary.md`, `purpose.md`, `code_map.json`, `AI_INSTRUCTIONS.md` and the issue files included, keeps `.claude/settings.local.json` out of git through `.git/info/exclude`, and does not touch the repo's own `.gitignore`, `CLAUDE.md` or `AGENTS.md` unless asked (`--share`, `--bridge`). It never changes a file git tracks. `hm init` warns when part of `.hivemind/` is already committed.

- **Claude Code's own memory stays with the project.** Claude Code normally keeps what it learns about a folder in `~/.claude/projects/`. In a HiveMind project it keeps it in `.hivemind/claude-memory`, next to the rest of the project's memory, and HiveMind adds it to the project's notes. Folders without HiveMind are not touched. `hm import claude-memory` reads one folder's memory only, and refuses when two folders share Claude Code's memory folder name, because it could not tell whose memory it is. A `.gitignore` inside `.hivemind/claude-memory` keeps it out of git even in a project set up with `--share`.

- **Reading across projects asks you every time.** A conversation reads its own project's memory, or scratch memory when it has no project. The one way across, `read_across`, runs only after Claude Code's own permission prompt, which shows you the source and the query: `hm setup` adds an ask rule for it, which no permission mode skips and no allow rule lifts. HiveMind refuses the tool when the rule is missing or the client is not Claude Code. It binds nothing, moves nothing and writes nothing.

- **Claude Code's usual memory folders are locked.** With its memory kept by HiveMind, Claude Code no longer uses `~/.claude/projects/<folder>/memory`, and `~/.claude/agent-memory` is subagents' memory that every project shares. Deny rules in Claude Code's user settings stop its file tools writing there in every permission mode, auto and bypassPermissions included, and the hook refuses a Bash or PowerShell command that names one of those folders unless it only reads (cat, ls, grep, Get-Content and the like, with no output redirected to a file). Reading them stays possible.

- **No memory in a folder that holds other projects.** `hm init` refuses a home folder, `Documents`, `Desktop`, `Downloads`, a OneDrive root and drive roots, where memory would reach every project folder inside, and asks before setting up a folder that contains other registered projects.

- **Older memory is not adopted silently.** A folder whose memory an older version wrote is used only after `hm init` upgrades it. Until then the commands, the MCP server and the session hook say so, and project discovery stops at that folder, so an outer project's memory never applies inside it.

- **Forgetting removes every copy.** `hm forget <id>` deletes a record from the log and from the summary, the issue files, the `hm export` and `hm wrap` blocks, the search index and the edit hook's cache. A note that came from Claude Code's memory loses its file too, so Claude does not bring it back. Issue numbers are never given out twice, so an old "#0003" never points at a different issue.

- **No dashboard on disk.** `hm dashboard` keeps no copy of every project's memory in a machine-wide folder. It only serves the pages from 127.0.0.1 while the command runs and writes no files of its own. The changes you make on a project's page go through the same code as `hm decision`, `hm note`, `hm edit`, `hm forget` and `hm fix`, into that project's memory only. `hm visualize`, which wrote `.hivemind/viz.html`, is gone, and `hm init` deletes a leftover copy. If an older install left a `dashboard/` folder in its machine-wide folder, it holds copies of project memory; delete it.

- **Nothing loads from the internet.** The per-project view used to load Google Fonts and d3 from the internet. The dashboard's pages now carry everything they need, and their Content-Security-Policy blocks any request to another site.

- **No update check.** `hm doctor` used to offer a version check against PyPI. It is gone: HiveMind is not published there, and `hm doctor` reads files on this machine only.

## Current gaps

1. **Other tools are not guarded.** File reads and shell commands in a session can still open another project's folder directly. `#name` chooses a project for HiveMind's memory, not for the assistant's file access. Switching on `/clear` needs the hooks.
2. **Memory committed before HiveMind stays committed.** Keeping memory local stops new files only; remove the rest from git with `git rm -r --cached .hivemind`.
3. **Git hooks run `hm` on every commit** (pre-commit, post-commit, post-merge), in this clone only. Inspect them in `.git/hooks/`; skip them with `hm init --no-hooks` and remove them with `hm hooks uninstall` or `hm init --undo`.
4. **A note outlives its file when you delete the file by hand.** Deleting a file in `.hivemind/claude-memory` yourself leaves its HiveMind note. Use `hm forget <id>`, which removes both.
5. **Sessions started in a subfolder of a project** have not been checked: Claude Code may keep its memory of that subfolder in `~/.claude/projects/` as before.
6. **While `hm dashboard` runs, a program running as you can change memory through it,** as it could by editing `.hivemind/` directly. The secret protects against websites, not against software already on the computer.
7. **A yes covers what you saw.** The prompt for `read_across` shows the project and the query; what comes back is in the conversation from then on, and HiveMind cannot stop Claude from repeating it. Its reply tells Claude to record none of it unless you ask.
8. **The shell guard reads the command as written.** A command that reaches Claude Code's memory folders without naming them (through a variable, a script, or a folder changed into by an earlier command) is not caught; the deny rules for file tools still hold. While a project keeps Claude Code's memory in Claude Code's own folder, `~/.claude/projects` is guarded by the hook alone, which a broken hook would not stop.

## Things that stay true after the gaps are closed

- **Memory goes to the AI vendor.** HiveMind does not send data anywhere, but when an agent reads memory, its content is sent to that agent's model provider as part of normal use.
- **The event log is append-only, except on purpose.** Do not type secrets into `hm log`, `note` or `decision`. Known token formats (OpenAI, Anthropic, GitHub, AWS, Google, Slack, Stripe, JWTs, bearer tokens and private keys) are redacted before writing; `HIVEMIND_NO_REDACT=1` turns redaction off. If one gets in, `hm forget <id>` removes it for good; there is no backup.
- **Memory files are instructions to agents.** Agents treat `AI_INSTRUCTIONS.md`, `purpose.md`, `summary.md` and Claude Code's memory as guidance, so text injected into them can steer an agent. Review changes to them like code. The code map repeats names, signatures and first docstring lines from the code, so a docstring written to steer an agent reaches it through the map as it would when the agent reads the file.
- **The MCP server is local.** `hm-mcp` talks over stdio, not the network, but any local client connected to it can write memory.

## Remove it from a machine

```powershell
hm watch --stop                     # in a project where you started a watcher
hm init --undo                      # optional, in each project: disconnect it and delete its memory
scripts\install.cmd --uninstall     # hm setup --remove, then HiveMind's environment, the hm command and its PATH entry
Remove-Item -Recurse ~\.hivemind    # optional: the project list, settings and conversation bindings
```

`hm setup --remove` (which the uninstaller runs) disconnects HiveMind from your assistants, removes its hooks, its deny rules and its ask rule, and takes the `autoMemoryDirectory` setting out of every registered project. Claude Code then goes back to `~/.claude/projects/`, which holds only what it knew before HiveMind; what it saved since stays in each project's `.hivemind/claude-memory`. On macOS and Linux, run `sh scripts/install.sh --uninstall` instead.
