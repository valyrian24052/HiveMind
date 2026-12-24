# Changelog

HiveMind changes, newest first.

## Unreleased

- Prepare the 0.5.0 source for public release: update the README and contribution guide, replace organization-specific examples and named workstation paths, and document privacy limits.
- Include the setup guide and installer scripts in source distributions.
- Keep settings-write failures nonfatal even if temporary-file cleanup also fails, and recognize case variants in the memory shell guard on every platform.
- Make the forget-cache regression test use the platform's real private cache layout.
- Keep imported archives, installer bundles, local memory and credentials out of Git and release packages.

## 0.5.0, 2026-12-24

### 2026-12-24, the search pointer reads the search

- **A shell command that searches nothing gets no pointer.** Claude Code runs the search hooks for a command it cannot take apart, such as one with a loop or a variable, whatever their `if` rules say. So `cd "…/Documents/…" && pytest` got a pointer to `find_symbol("Documents")`, named after the folder in its `cd` (#0026). The pointer now comes only when a part of the command runs `rg`, `grep`, `git grep` or `Select-String`, and it names what that search looks for (`-e`, `-Pattern`, or its first argument that is not an option), not the first quoted text in the command.
- **One search, one pointer.** When several hooks ask about the same search within 5 seconds, only the first gets the pointer; it used to be shown up to four times.

### 2026-12-23, The code map replaces PROJECT_MAP.md

Sessions did not read the hand-written `PROJECT_MAP.md` and searched the code instead, and `structure.json` found no imports in a src layout (#0024). The map is now built from the code, kept current, and asked through tools:

- **`.hivemind/code_map.json`** holds every file of the project and, for Python and JavaScript/TypeScript, what each one defines (functions, classes, methods, module variables, with lines, signature and first docstring line), what it imports, and where each definition is used and from which function. Python is read exactly (src layouts, relative imports, re-exports, `self.` through base classes, locals of a known class); JavaScript and TypeScript by pattern, so their uses are matched by name. A call on an object of unknown type is shown as "possibly". It is derived from the code, never from memory, and git ignores it.
- **It follows the code.** The hook after an edit re-reads the files Claude changed; every question first re-reads the files whose time or size changed since, and drops deleted ones, which catches shell moves, git checkouts and your own edits. The MCP server brings a project's map up to date in the background when a session starts. `hm map --build` reads everything again; it is never needed day to day.
- **Three tools ask it:** `get_project_map(path)` (the folders and most-imported files; a folder's files; a file's outline with what it imports and what imports it), `find_symbol(name)` (where something is defined and used), and `who_uses(target, depth)` (what uses a definition or file; depth 2 or 3 adds what uses those, and the tests that reach it). `hm map` answers the same from the terminal: `hm map <path>`, `--find`, `--uses ... --depth`.
- **Sessions are pointed at it.** The rules (version 9) say to ask the code map, not the code; the brief says what the map holds. Before a Grep, a Glob, or a shell `rg`, `grep -r`, `git grep` or `Select-String`, Claude Code calls `code_search_hint` on HiveMind's running MCP server (a hook of type `mcp_tool`, so no process starts and searches are no slower). Until the conversation has asked the map, it adds a pointer, naming the `find_symbol` call that answers that search. Needs Claude Code 2.1.328 or later and `hm setup` once; `hm check` shows the hooks as out of date until then. The `code_map` hook setting turns both the updates and the pointer off.
- **`purpose.md` replaces `PROJECT_MAP.md`.** The project's purpose, which the brief, the summary and the dashboard show, is now `.hivemind/purpose.md`. At each project's next session start (or `hm setup` for all), the purpose moves out of `PROJECT_MAP.md` and that file is deleted; so is a leftover `structure.json`. `hm init` no longer writes a structure section from the manifests; `--no-stack-detect` is kept for old scripts and does nothing. A reply that edits `purpose.md` or `plan.md` counts as a record for the Stop reminder.
- **The dashboard's Map** draws its files and import links from the code map, with the map's overview beside them in the developer view; the simple view's "About this project" shows `purpose.md`.

### 2026-12-22, Recording what the code taught

A conversation answered a question from the code after a memory search found nothing, and nothing asked it to record what it found: it changed no files, and the reminder for talk alone waits 8 replies. Three changes:

- **The rules** (version 8) add: record what you learned from the code or files that memory did not have (what something means, where it lives, why it works that way), so the next session does not search again. Each project picks them up at its next session start.
- **An empty search says so.** When `search_events` finds nothing in the conversation's project, its reply adds: record the answer once you find it. `hm search` says the same with `hm note`. A read across projects (`read_across`) does not.
- **The Stop reminder covers looking, not only changing.** It reads the conversation's transcript from where its last check stopped. A reply that read or searched the project's files (Read, Grep, Glob, or a shell command such as `grep` or `cat`) and recorded nothing gets a reminder at once, naming what it looked at and any memory search that found nothing; again after 3 such replies. A record, or an edit to plan.md or the map, starts the count again. HiveMind's own folder and other projects' files do not count, nor does what came before the session started. The same `stop_reminder` setting turns it off. No new hook: `hm setup` is not needed.

### 2026-12-22, HiveMind on its own

- **`hm edit --location`** points a record at the file it is about, for example after the file moved, so `precheck_file` and the edit hook find it under the new path. `--location ""` removes it. The id and date stay, as with `--summary` and `--notes`.
- The docs no longer describe HiveMind by comparison with the code it started from, and the baseline tag is gone. Git history is unchanged.

### 2026-12-21, Claude records without being asked

Users had to keep telling Claude to write its plan, decisions and notes to HiveMind. Three changes, so it does that on its own:

- **The rules start with recording** (rules version 7): record as you go, without being asked, at the moment it happens. A plan goes into `.hivemind/plan.md` the moment it is made or changes, in plan mode, a to-do list or the conversation, and its boxes are ticked as steps finish. A decision is recorded the moment it is made, by the user or by Claude. The rules say a useful line is never clutter, against the habit of saving little. Each project's rules update at its next session start (the old file is kept as `AI_INSTRUCTIONS.md.bak`). The MCP server's own instructions, which Claude Code keeps for the whole session, say the same in one line.
- **A plan approved in plan mode goes into plan.md.** The PostToolUse hook now also runs on `ExitPlanMode`: when the user approves a plan, Claude is asked to put it in `plan.md`, one checkbox per step, before it starts. Not for a plan the user turns down, nor outside a project. Run `hm setup` once to add it; until then the setup checklist says the hooks are out of date. New switch: `plan_prompt`.
- **The reminder at the end of a reply comes back, and covers talk too.** It used to come once per conversation, only when files were changed and nothing at all was recorded. Now unrecorded edits get it at once the first time, then after three more replies; a conversation without edits gets it after eight replies with no record (plans and decisions made in talk alone). A record, or an edit to `plan.md` or `PROJECT_MAP.md`, starts the count again. It still never comes while Claude is answering a hook, and `stop_reminder` still turns it off.

## 0.4.0, 2026-12-21

### 2026-12-20, a simple view of the dashboard

- **A second view, in plain words,** for people who read and tidy memory on the dashboard and never use the terminal. It shows the same memory as the developer view and makes the same changes. *Simple* and *Developer* at the top of every page switch between the two; the choice is kept in a cookie (`hm-view`), and `hm dashboard --simple` starts in the simple view. Light, dark or the computer's own setting, as before.
- **All projects** opens on how much Claude remembers and how each project was left (a problem in progress, ended on a fix, quiet for months). The chats outside projects are listed below, and one can be moved into a project there.
- **A project's page** opens on an overview: where things stand in one sentence, the last chat with Claude, the key numbers, open problems, the plan, the latest decisions and notes, recent activity, the busiest files and memory strength. Beside it:
  - *Decisions & notes*: add, edit, remove. A new decision can replace an old one.
  - *Problems*: what went wrong, what was tried and what didn't work; mark one as resolved.
  - *Plan*, *History* (every memory by day) and *Files* (each file's trouble, and the map).
  - *Code history*: the git commits in words, when the project has a repository.
  - *Tidy up*: what `hm review` finds, with the same fixes as Review.
- **Words for everyone:** memories, Problem 3, "didn't work", "Memory strength: Basic · 37 of 100".
- **Nothing can be undone, so it asks first.** Removing a memory, resolving a problem or marking a decision as replaced opens a confirmation that shows the whole item and says the change is permanent.
- **One part fails alone.** Each part of a simple page runs in a script of its own: if one breaks, the others still work, and the error names the file.
- **Long memories are edited whole.** The pages got the first 1,200 characters of each memory, so editing a longer decision or note on the dashboard saved only that part (#0015, both views). Decisions, notes and ideas now come whole up to 4,000 characters, the most a page may save. A longer one shows its beginning, and the server refuses to change it in place; a decision in force can still be replaced by a new one.
- **Plan steps are counted one way everywhere,** by the server and in both views: a bullet or number, `[ ]` or `[x]`, then words. A step that holds only `**` or backticks no longer counts (#0010).
- In memory text, a link whose address holds brackets shows whole, without a stray `)`, and `__` inside a word (`mcp__hivemind__read_across`) no longer turns bold (#0013).

### 2026-12-20, reading across projects, with your yes each time

- **`read_across(source, query)`**, a new tool, reads memory from outside the conversation: scratch memory or another project from a project's conversation, or a project from a conversation outside any project, without choosing that project for it. With a query it searches (as `search_events` does); without one it returns that memory's summary. It never binds the conversation, moves nothing and writes nothing, and its reply says whose memory it is and not to record any of it unless you ask.
- **Claude Code asks you before every call.** `hm setup` adds `mcp__hivemind__read_across` to `permissions.ask` in Claude Code's user settings (under the name you registered the server by, if not `hivemind`). An ask rule makes Claude Code ask in every permission mode, auto and bypassPermissions included, and outranks every allow rule, so "always allow" and allow-all rules do not lift it: there is no standing yes. Without the rule, or in a client other than Claude Code (such as Codex), HiveMind refuses the tool. `hm setup --remove` takes the rule out; `hm check` has a "Reads across projects" line.
- A call naming another project in a bound conversation is still refused, and now says that `read_across` can read it if the user asked to.

### 2026-12-20, the lock on Claude Code's usual memory folders

- **Claude Code's own memory folders are locked.** `hm setup` adds two rules to `permissions.deny` in Claude Code's user settings: `Edit(~/.claude/projects/**/memory/**)` (its memory of a folder when no setting says otherwise, which a session started before the setting, or Claude writing an old path, would still use) and `Edit(~/.claude/agent-memory/**)` (subagents' `memory: user` folder, which every project shares). They hold in every permission mode, auto and bypassPermissions included. Every other rule is kept; nothing is written while Claude's memory outside projects is not HiveMind's (`hm hooks set claude_memory off`, a value of your own, `autoMemoryEnabled: false`), and rules already written are then taken out. `hm setup --remove` takes them out. `hm check` has a "Memory lock" line.
- **Shell writes there are refused.** A new PreToolUse entry for Bash and PowerShell, filtered with `if` so Claude Code starts the hook only for a command that mentions those folders, refuses one that does more than read (cat, ls, grep, find without `-delete`, Get-Content and the like, with no output redirected to a file). The file tools get the same refusal from the hook, with a reason that says where memory goes instead. `hm setup` installs the entry; until then `hm check` says the hooks are out of date.
- A project with HiveMind's memory handling off is pinned to Claude Code's own folder for it, inside `~/.claude/projects`. A deny rule cannot leave one folder out, so while such a project exists the projects rule stays out and the hook guards those folders, letting that project's conversations write its own folder. Pinning or unpinning a project updates the rules.

### 2026-12-20, `#name` by its start

- **The start of a name picks a project.** `#hive` chooses `hivemind` when no other project's name or alias starts that way; it needs at least three letters. When several do, the prompt stops and names them, so you can type more. A name that starts code (`#include`, `#region`) is never taken as the start of one.
- **Other `#words` reach Claude.** A prompt that starts with a `#word` that is no project and looks like none (`#todo`, `#urgent:`) goes to Claude untouched instead of being refused. One that looks like a typo of a project's name still stops with "Did you mean #<name>?", so it is not sent without the project you meant.

### 2026-12-20, scratch memory on the dashboard

- **Move a scratch session into a project.** Select a scratch session on the main page and its side panel asks "Belongs to a project?": pick one of your projects and press move. Its items are copied into that project once, as when the project is chosen in the conversation (issues take the project's next numbers, each item says where it came from), and the scratch copy stays, marked "moved into <project>". If that chat is still open, what it saves next goes to the project too. The change is checked like a project page's (the page's secret, its origin, JSON) and listed in the terminal.
- **Projects and scratch sessions are listed apart.** Scratch sessions have a panel of their own below the projects, with a dashed border and their own columns (items, open, last); the filter and the arrow keys cover both.
- **Claude is told to record generic work.** A session outside any project used to hear only that HiveMind "keeps" notes in "this conversation's" scratch memory, so it saved nothing and said its notes would not carry over. The session's first notice and the server's instructions now say to keep what is worth having as you go, as in a project, and that scratch memory is shared by all sessions outside a project.

### 2026-12-20, Claude's own memory outside projects

- **Outside projects, Claude Code's memory goes into scratch memory.** `hm setup` (and `hm init`) sets `autoMemoryDirectory` in Claude Code's user settings to `~/.hivemind/claude-memory`, one folder for every session outside a project, so Claude's memory there is never off and never scattered. Projects keep their own folder: a project's local setting wins, so `hm setup` checks every registered project, and one with Claude's memory turned off (`hm hooks set claude_memory off`) is pinned to Claude Code's own folder for it rather than falling into scratch memory. A value of your own, `autoMemoryEnabled: false`, or a broken settings file is left alone. `hm setup --remove` takes the key out; `hm check` has a "Scratch memory" line. Applies from Claude Code's next session. Claude's earlier memory of folders that are not projects stays where it was, but is no longer loaded.
- Each memory file a session saves there becomes a note in that session's scratch memory (only the file it wrote), and moves into a project with the rest when the user picks one.
- A conversation that chose its project after starting outside one still has scratch memory's folder as Claude's memory folder. Saving there is refused, with the project's own `.hivemind/claude-memory` named instead.
- The shared `MEMORY.md` index keeps its newest entries: past 150 lines or 20 KB the oldest lines go (Claude Code loads 200 lines or 25 KB). The files and their notes stay.

### 2026-12-20, reading scratch memory

- **Sessions outside any project share scratch memory.** In a session with no project, `search_events` searches the scratch memory of every such session, each match naming the session it came from, and `get_summary` lists this session's records first, then the others', newest first (cut at 12,000 characters). Scratch memory already moved into a project is left out: it is that project's now. Projects are never read this way. The other reads still ask for a project, and so does a session whose id is unknown.

### 2026-12-20, choosing a project

- **The first message asks which project.** A Claude Code session with no project now gets one line at its start, telling Claude to ask the user, once, whether the work belongs to one of their HiveMind projects (names only, never paths) or is generic. Off with `hm hooks set session_brief off`. Nothing is asked when no project is registered.
- **Choosing a project moves scratch memory into it.** When the user picks a project for a session that kept scratch memory, with `#name` or a HiveMind call naming the project, what the session kept is copied into that project, once: issues take the project's next numbers, their attempts and fixes follow, and each item notes where it came from. The reply says how many moved. The scratch copy stays, marked with the project; the dashboard shows "moved into <project>".

### 2026-12-20, scratch memory (first step)

- **Sessions outside any project keep scratch memory.** A Claude Code session with no project (a chat in the desktop app's Code tab with no folder chosen, or Claude started in a folder that is not a HiveMind project) used to have its notes refused. Now `add_note`, `add_decision`, `log_issue`, `record_attempt` and `record_fix` save them to that session's own scratch memory, in `~/.hivemind/scratch/<session id>/`, and the reply tells Claude to ask the user whether the work belongs to a project. Scratch never binds the session, so naming a project still works afterwards; reads still ask for a project. A session whose id is unknown (no hooks) still gets the old refusal, and a wrong project name is still an error.
- Each scratch session is titled the way Claude Code shows it: the desktop app's chat title (`custom-title`) or the terminal's and VS Code's (`ai-title`), read from those lines of the session's transcript only. Until there is one, the date it started.
- **Dashboard:** a Scratch group below the projects lists every session with scratch memory, newest first. Selecting one shows where it was left and its timeline in the side panel; it has no grade, no plan and no page of its own.

### 2026-12-20, dashboard: editing, review, plan lanes and git

- **Decisions & notes can be changed on a project's page.** Edit a decision's or a note's text in place (secrets are scrubbed, as with `hm edit`), add new ones, and remove them for good (as with `hm forget`, every copy included). A new decision can replace one in force; editing a decision can keep the old wording in the history as a replaced decision. Removing a decision that replaced another puts the older one back in force, and the page says so first.
- **Review tab.** What `hm review` finds, as cards: possible conflicts, repeats, out-of-date entries and an overfull summary. Each entry has a tick box; the suggestion (keep one, remove the rest; close duplicate issues) is ticked already. Remove the ticked entries, close the ticked issues with one reason, or mark the older of two decisions as replaced by the newer (new: `memory_control.retire`, which sets the newer one's `supersedes` in place). The review runs after the page has loaded and is reused while the log is unchanged, for up to a minute.
- **Plan tab in three lanes.** Each `##` section of `plan.md` goes to a column by its heading: Now; Next (with Ideas); Shipped, then Not planned. Each heading shows its open and done boxes. A heading that names no lane stays with the one before it; a plan without such headings keeps the old flow. Numbered lists broken by nested points keep their numbers.
- **Git tab**, when the project is in a git repository (or, if it is not, has one in a folder one level down, such as `dev/`): the newest 400 commits on every branch, tag and remote as a graph, one coloured lane per branch, merges and the checked-out commit marked, with "show more" up to 4,000. Click a commit (or move with the arrow keys) to read its whole message beside the graph, at the bottom of a narrow window: the description, trailers such as Co-Authored-By set apart (without their email addresses), its parent and the commits after it as links, and a button that copies the hash. The address keeps the chosen commit (`#git/<hash>`). It runs `git log` read-only.
- **How a change reaches the server.** The dashboard was read only; a change is now a POST to `/api/p/<id>/<action>`, accepted only with the secret this run of the server put in the page (`X-HiveMind-Token`), an `Origin` naming the server, `Sec-Fetch-Site: same-origin` when sent, and a JSON body of at most 64 KB. The pages' Content-Security-Policy adds `connect-src 'self'`. Each change is listed in the terminal, and the page reloads on the same tab and says what was done.
- Number keys reach every tab (8, or 9 with Git); the footer says how many.

### 2026-12-19, wave 2

#### Claude Code's own memory moves into the project

- `hm init` points Claude Code's auto memory at `<project>/.hivemind/claude-memory`: it sets `autoMemoryDirectory` in the project's `.claude/settings.local.json` to that folder's absolute path, with forward slashes, and keeps every other key in the file. Claude Code uses the new place from its next session. A file that is not valid JSON, or that git tracks, is left alone, and a value pointing somewhere unrelated is the user's own and stays. A value pointing into another folder's `.hivemind/claude-memory` means the project folder moved or was copied, and is corrected.
- When git does not already ignore `.claude/settings.local.json`, a line in the repository's `.git/info/exclude` keeps it out of git. That file is never committed, so the repository's tracked files do not change.
- Claude Code's earlier memory of the folder, in `~/.claude/projects/<folder>/memory/`, is copied into the new folder once, so Claude keeps what it knew. The originals stay; `~/.claude` is only ever read.
- Every memory file Claude Code writes there becomes a HiveMind note: at every session start (the SessionStart hook and `start_session`) and at once when an Edit or Write touches the folder (PostToolUse). A changed file updates its note. Absorbed notes are left out of the brief, because Claude Code loads that `MEMORY.md` itself; `start_session` keeps them, for Codex.
- `hm forget <id>` on such a note also deletes its file and its line in `MEMORY.md`, so Claude does not bring it back.
- **No `hm init` in every folder after an update.** Each session start brings the project's own setup up to date: the memory setting (written when missing, corrected when the folder moved) and `AI_INSTRUCTIONS.md`. `hm setup` does the same for every registered project, one line each. When nothing is out of date, nothing is written and no program starts.
- The rules (`INSTRUCTIONS_VERSION` 6) name `.hivemind/claude-memory/` as the second exception to "never edit `.hivemind/`". Projects pick them up at their next session, keeping a `.bak`. A bridge block in `CLAUDE.md` or `AGENTS.md` from before wave 1 still carries the long rules, without this exception; `hm init --bridge` replaces it with the short one.
- `hm check` and the `hm init` checklist have a "Claude memory" line.
- Opt out with `hm init --skip claude-memory-redirect` for a new project, or `hm hooks set claude_memory off` (add `--machine` for every project); HiveMind's setting is then taken out at the next session start or `hm setup`. `hm init --undo` and `hm setup --remove` take the setting back too. Claude Code then returns to `~/.claude/projects/`, which holds only what it knew before; what it saved since stays in `.hivemind/claude-memory`.
- Folders where `hm init` has not run are never touched: Claude Code keeps its memory there as before, and a later `hm init` brings it in.

#### Fixes found by the docs review

- `.hivemind/claude-memory/` is never committed, `--share` included: a `.gitignore` holding `*` inside the folder makes git ignore it. It is written when the folder is first made or found, at `hm init`, a session start or a memory save.
- After an upgrade, `hm` no longer says to rerun `hm init` in each project: projects update themselves at their next session, and `hm setup` does them all at once.
- `hm wrap` no longer crashes copying to the clipboard on macOS and Linux: `subprocess.Popen` was given a timeout it does not take.

#### Dashboard

- On the list of projects, `o` or `Enter` opens the selected project's page wherever the focus is, except in a text box. Before, `Enter` right after clicking a button (a timeline filter, the theme) pressed that button again. The open link shows its key, and the footer lists `o or enter` and `r`.
- Project pages are addressed by the project's id, `/p/<id>`, instead of their place in the project list, `/p<i>.html`, which changed whenever a project was added or removed. **Old bookmarks to `/p<i>.html` now get the not-found page.** The list remembers its selection by id, and a project page's way back uses it.

#### Issue numbers are never given out twice

- `hm forget --with-issue` could remove the highest issue from the log, and the next new issue then got that number again, so an old "#0003" pointed at a different issue. The highest number given out is now also kept in `.hivemind/.issue_high_water`, which only ever goes up. New issues take one above the larger of the log and the mark. Every rewrite of the log (`hm forget`, `hm edit`) records the mark first, so projects from before it are covered too. The format of `events.jsonl` is unchanged.

#### Tests

- `HM_TEST_WHEEL` (a wheel, or a folder holding one) lets `tests/test_installer.py` check a wheel built another way, for example with `pip wheel --no-deps -w <folder> .`. The check also compares each file in the wheel with the source, so a wheel built before a change fails, and names the seven dashboard files.

### 2026-12-19, wave 1

#### One-step install, `hm setup` and `hm check`

- `scripts/install.py` installs HiveMind for the current user, using Python's standard library only: its own environment in `%LOCALAPPDATA%\HiveMind\venv` (`~/.local/share/hivemind/venv` on macOS and Linux), the `hm` command in `~/.local/bin`, that folder on the user's PATH (the registry plus a settings-change broadcast on Windows, a marked block in the shell's startup file elsewhere), then `hm setup`. It refuses Microsoft Store Python and, on Windows, stops before changing anything while a running program (Claude Code, Codex, `hm`) holds HiveMind's files open. Safe to run again. `--from` installs from a checkout, a wheel or a folder of wheels, local files first, so a folder that holds every wheel needs no network. Also `--uninstall` (runs `hm setup --remove` and takes out only what the install added; project memory stays), `--prefix`, `--bin-dir`, `--python`, `--skip-setup` and `--no-path`.
- `scripts/install.cmd` only finds a Python (`py -3`, then a `python.exe` outside WindowsApps) and runs `install.py`. It uses no PowerShell, so a signed-scripts-only execution policy does not matter. `scripts/install.sh` does the same on macOS and Linux.
- `hm setup` connects HiveMind once per computer, for every project, to Claude Code, Codex or both: asked once and remembered in `~/.hivemind/settings.toml`, changed with `--agent`. It registers the MCP server at Claude Code's user scope (`claude mcp add --scope user`) and with `codex mcp add`, or in `~/.codex/config.toml` when `codex` is not installed. It replaces stale entries, removes the per-folder Claude Code entries older versions of `hm init` added (under every spelling of the folder's path), and installs the hooks. `hm setup --remove` takes it all back without touching project memory; `--print-config` prints a config for other clients and changes nothing. This replaces the per-folder `claude mcp add --scope local` that `hm init` used to run.
- `hm init` runs the machine setup itself and asks as little as possible: it shows the plan, asks which assistants only when the computer has no answer yet, and confirms once; `--yes` asks nothing. It ends with a checklist and a first message to paste into the assistant, and prints no config to paste.
- `hm check` prints that checklist for this project and computer, and exits 1 while something needs doing. Hooks that an older version installed show as "out of date - run hm setup", not "not installed".
- A `purpose` seeder fills the project map's purpose from the README, the manifests, the docs or the repository's agent files, else describes the folder layout, and marks it for the first AI session to check. `claude-memory` is a built-in seeder too (`--skip claude-memory`). Add-on seeders load from the `hivemind.seeders` entry-point group.
- `hm project register`, `hm project scan` and `hm init` refuse the home folder: its `.hivemind` is HiveMind's own machine folder.
- `hm --version`.
- `docs/SETUP.md` is a plain-language setup guide.

#### Automatic memory through Claude Code hooks

The one hook command, `hm-edit-hook`, now serves six Claude Code events. `hm setup` (or `hm hooks install --agent claude-code`) registers all of them and replaces older HiveMind entries.

- **SessionStart** puts a brief in context, at most 6,000 characters, opening with "HiveMind brief for <name>": the project's rules first (the text `start_session` returns), then its purpose, where work left off, open issues, live decisions, the next plan items and the setup checklist while setup is pending. It replaces the `start_session` call. Rules too long for their 3,000-character share are cut between two rules, never inside one, and the brief then asks for `start_session`.
- **UserPromptSubmit**: a prompt that starts with `#name` binds the conversation to that project and adds its brief. `#?` lists the project names to the user only. An unknown name is refused with a suggestion, and a project folder refuses another project's name: one folder, one project.
- **PostToolUse** notes which files the conversation changed, in `~/.hivemind/sessions/activity-<id>.*`, never in `events.jsonl`.
- **Stop** reminds the agent once per conversation to record what it learned, when it changed files and recorded nothing since the last check.
- **SessionEnd** deletes that conversation's activity files.
- Each hook can be turned off in a `[hooks]` table: in `.hivemind/config.toml` for a project, or in `~/.hivemind/settings.toml` for the machine. `hm hooks status` shows them; `hm hooks set <name> on|off [--machine]` changes one. The names are `session_brief`, `edit_lessons`, `prompt_select`, `activity`, `stop_reminder` and `claude_memory`.
- A conversation's binding outranks the folder it works in. A conversation bound to one project that works in another project's folder gets no memory at session start, and the other project is not named.

#### Shorter guidance

- The rules live once, in `AI_INSTRUCTIONS.md`, which `start_session` returns. The MCP server's instructions and the `CLAUDE.md`/`AGENTS.md` bridge only send the agent to `start_session`, unless a "HiveMind brief" is already in context. The older Setup Mode text is gone: the setup checklist covers setup. Tool descriptions are shorter. Together, the guidance a session loads went from about 4,300 tokens to about 500; a test keeps it under 1,000.
- `INSTRUCTIONS_VERSION` 5: `hm init` rewrote an older `AI_INSTRUCTIONS.md` and kept a `.bak`.

#### Search

- `hm search` and `search_events` list the best matches first: how well each matches, then the kind of record (open issues and current decisions above notes), then age. Decisions a newer decision replaced are left out unless asked for (`hm search --superseded`, `include_superseded`).
- `.hivemind/index.sqlite` is a local SQLite full-text index of the event log. It follows the log as it grows and is rebuilt when the log is rewritten. It is a disposable cache, never committed; without SQLite full-text search, search reads the log as before.
- `--semantic` (`mode="semantic"`) finds similar wording, locally, with no model download and no new dependency.
- Token budgets: `search_events` 1,500 (`tokens`), `get_context` 2,000, `start_session` 8,000. The least important lines go first, the rules are never cut, and a note says what was left out.
- `hm search` gains `--limit` (`-n`, default 20).

#### Memory review and a compact summary

- `hm review` and the MCP tool `review_memory` list what makes memory noisy, with the event ids and the call that tidies each item: repeats, decisions that may disagree, open issues quiet for 30 days, entries that point at deleted files, and summary sections too long to show. They change nothing. The fixes use existing calls: `add_decision(summary, supersedes="<id>")`, `record_fix(summary, issue_id="<id>")` and `hm forget <id>`.
- `summary.md` is in priority order (Project purpose, Open issues, Decisions, Recent notes, Recently fixed, Key files) and stays within 12,000 characters. Open issues are never dropped: past the budget they are named by id.

#### Memory control

- `hm forget <id>` removes a record for good: from the log, which is rewritten in place with no backup, and from every copy (summary, issue files, the `hm export` and `hm wrap` blocks, `context_inject.md`, the search index and the edit hook's cache). An issue with attempts or a fix is refused unless `--with-issue` removes the whole thread. It asks in a terminal; elsewhere it needs `--yes`.
- `hm edit <id> --summary/--notes` corrects a record in place. Its id and date stay, and `edited_at` is added.
- `hm export --format md|json [-o file]` exports this one project's whole memory, without paths. Plain `hm export` still writes the `CLAUDE.md` block.
- `hm import claude-memory [--apply]` brings in Claude Code's memory of this folder only, one note per file, without duplicates. It refuses when another folder maps to the same Claude Code memory folder, or the path is too long to map.

#### Dashboard: `hm visualize` folded in

- **`hm visualize` is gone.** Its useful views are now each project's page on the dashboard: Overview, Timeline, Issues (with what was tried and what fixed them), Decisions & notes, Files, Map and Plan. `1` to `7` switch tabs, `[` and `]` move between projects, `Esc` goes back. `hm init` deletes a leftover `.hivemind/viz.html`.
- The pages use the whole window width.
- Every page is self-contained and carries a Content-Security-Policy with a fresh nonce per response, so nothing loads from or goes to the network; the per-project view no longer loads Google Fonts and d3. The server answers GET and HEAD only, and only to requests addressed to `127.0.0.1` or `localhost`.

#### Fixes and changes from the merge

- Machine hook settings live in `~/.hivemind/settings.toml`, never in a `config.toml` there: a `.hivemind` holding `config.toml` is how a project's memory is recognised.
- The `.gitignore` keeps `docs/` out except `docs/SETUP.md`.
- The test suite waits up to 60 seconds for the MCP server to start, so a busy machine no longer fails those tests.

### Standalone HiveMind

HiveMind 0.4.0 has names of its own. Only `src/hivemind/legacy.py` knows the older names, so that what an older version left on disk can be recognised and upgraded.

- The import package is `hivemind` (`src/hivemind/`) and the distribution `hivemind-memory`, version 0.4.0; plain `hivemind` is an unrelated project on PyPI. The commands stay `hm`, `hm-mcp` and `hm-edit-hook`. In an existing venv, uninstall the old distribution and run `pip install -e .` again, so the launchers call the new package, and copy `hm.exe` to your PATH folder again.
- Project memory lives in `.hivemind/`, machine-wide state (project list, conversation bindings, doctor state) in `~/.hivemind/`. The environment variables are `HIVEMIND_HOME`, `HIVEMIND_ROOT` and `HIVEMIND_NO_REDACT`; the older names are no longer read.
- The MCP server is called `hivemind`: in its own name, in the Claude Code entry `hm init` adds, and in the configs `--agent` writes. A client entry that starts the server under its older command or module name is no longer taken for this server, because another install may still answer to those names.
- Blocks written into a project's files carry the new name: the CLAUDE.md and AGENTS.md bridge, the git hook blocks, the `hm export` and `hm wrap` blocks, and the `hivemind-instructions` marker in AI_INSTRUCTIONS.md. Code that refreshes or removes a block also recognises the older markers, so an upgrade replaces an older block instead of adding a second one. `INSTRUCTIONS_VERSION` is 4, so `hm init` rewrites an older AI_INSTRUCTIONS.md and keeps a `.bak`.
- `hm doctor --online` and `--auto/--no-auto` are gone: there is no published release to compare with, and HiveMind makes no network calls of its own. The visualize page lost its update check and its outside links. `pyproject.toml` has no project URLs.
- **Upgrading a folder.** A folder whose memory an older version wrote is not used silently: the CLI, the MCP server and the session hook say "This folder has memory from an older version. Run `hm init` here to upgrade it.", and project discovery stops at that folder, so an outer project's memory never applies inside it. In that folder, `hm init` (with `--dry-run`, the plan shows "upgrade older memory") first moves the older memory folder to `.hivemind/` and deletes its stale watcher and page files, then copies the project's id, alias and tags from the older project list so the project keeps its name, and takes the older blocks out of CLAUDE.md, AGENTS.md (a file that held nothing else is deleted, as `--undo` does), `.gitignore` and the git hooks. The usual steps follow. If the move fails, for example because a program still has a file in it open, init stops before writing anything.
- `hm init` reads the older project list but never changes anything in the older machine-wide folder: another install may still use it. Claude Code's older local entry for the folder is left in place as well; `hm init` prints the `claude mcp remove` command for it.
- While the older memory folder still exists next to `.hivemind/`, `hm init` leaves it and its blocks and `.gitignore` lines alone: those lines keep its raw log out of git. `hm init --undo` never deletes it.
- In a shared project (`--share`), one person upgrades and commits the move. Teammates pull, move their own `events.jsonl` (never committed) from the older memory folder into `.hivemind/`, and run `hm init` to replace the older blocks in their git hooks.
- Running an older version in a folder that HiveMind also serves is not supported: HiveMind treats the older folder and markers as its own.

The entries below were written before 0.4.0. Names and paths in them are given as they are now.

### Fixes

- The Claude Code hook is installed in exec form: `"command"` is the exe path, `"args": []` and `"onFailure": "continue"`. In shell form, a Windows session that could not find Git Bash ran the quoted path through PowerShell, which ran nothing, and that failure blocked every Edit and Write. A failing hook now never blocks an edit. Codex keeps the shell form. Run `hm hooks install --agent claude-code` once to replace an existing entry.
- `precheck_file` no longer calls `PROJECT_MAP.md` and `plan.md` "regenerated from the event log, do not edit": they are written by hand. The rules in `AI_INSTRUCTIONS.md`, which `start_session` returns, name them as the exception to "never edit `.hivemind/`". (At first the MCP server's instructions and the CLAUDE.md bridge named them; since wave 1 those only point to `start_session`.)

### Cold start: `hm init` on an existing project

- `hm init` refuses a home folder, `Documents`, `Desktop`, `Downloads`, a OneDrive root or a drive root, and asks before setting up a folder that contains other registered projects.
- `--dry-run` shows the plan and writes nothing. In a terminal, `hm init` shows the plan and asks once; elsewhere it runs, and blocking warnings need `--yes`.
- Memory stays on this machine by default: `.hivemind/.gitignore` (`*`) makes git ignore the folder, and nothing writes the repo's `.gitignore` any more. `--share` commits the shared memory files instead. `initialize()` takes `share`.
- `CLAUDE.md` and `AGENTS.md` are no longer written by default; `--bridge` adds the block. The SessionStart hook now tells Claude the conversation's project instead, unless the project's CLAUDE.md already has the block. The file watcher is off by default (`--watch`); `--no-watch` and `--no-claude-md` remain as hidden no-ops.
- Seeders (`cold_start.py`): `map`, `structure`, `git` (as before), plus `adr` (decision records as decisions, superseded ones skipped) and `agent-docs` (one note naming the repo's agent rule files). `--skip <name>`. Provenance is in `notes`, because `capture_source` is validated and older readers would reject a new value. Re-running seeds nothing twice.
- Claude Code was connected for the folder only with `claude mcp add --scope local`, replacing an earlier entry under the server's name for that folder. (Replaced in wave 1: `hm setup` registers one server at user scope and removes these per-folder entries.) `init` no longer prints the shared "paste this once" config; `--mcp-config-single` prints a config pinned to the project. It offered to install the session hook when it was missing (since wave 1, `hm init` runs `hm setup`, which installs the hooks).
- `.hivemind/setup.json` records what init did. While its status is `pending`, `start_session` opens with a setup checklist; the new `complete_setup` tool records a note and ends it.
- `hm init --undo` disconnects the folder and deletes its memory: local Claude Code entry, git hook blocks, bridge blocks, `.gitignore` lines, registry entry, conversation bindings, then `.hivemind/`. It asks in a terminal and needs `--yes` elsewhere.
- Error messages name `hm init` instead of the older command.

### Commands renamed to `hm`

- The commands are now `hm`, `hm-mcp` and `hm-edit-hook`. This package no longer installs the older command names, so on a machine that also has an older install, those names always mean that install.
- `hm hooks install` replaces the edit hook entry under its earlier command name instead of adding a second hook, and `hm hooks uninstall` removes it.
- Git hooks written by `hm init` fall back only to `hm` on PATH, never to the older command names.
- `INSTRUCTIONS_VERSION` is 3, so `hm init` refreshes an existing project's `AI_INSTRUCTIONS.md` (keeping a `.bak`): the commands it names changed.

### Switching projects on `/clear`

- `/clear` and `/resume` now move the project binding with the conversation. Claude Code keeps one MCP server per session and does not restart it on `/clear`, so `hm-edit-hook` now runs on every SessionStart and writes the current session id to `~/.hivemind/sessions/claude-<pid>.json`. Before each call, an MCP server that was not started for one project reads its parent's marker. A new conversation starts with no project; a resumed one gets its own project back from `~/.hivemind/sessions/session-<id>.json`. New module `session_marker.py`.
- Servers started for one project, and clients that send no session id, behave as before. A marker older than the server is ignored, because process ids are reused.
- The refusal and `list_projects` say "Run /clear or start a new session" once the server has seen the hook, otherwise "Start a new session".
- `hm hooks install --agent claude-code` registers SessionStart for every source instead of compaction only.
- The edit hook shows lessons only for the conversation's project: the bound one, or the one the session's folder is in. Before, it showed lessons for whichever project an edited file belonged to.

### Dashboard

- `hm dashboard` only serves the page from 127.0.0.1 until Ctrl+C; the static snapshot in the machine-wide `dashboard/` folder and `--output` are gone (`--serve` is still accepted). The per-project full view was rendered into a private temp folder and deleted once sent; since wave 1 the dashboard serves each project's page itself and writes no files at all.

- Redesigned the `hm dashboard` page: dark by default with a light theme (`t`), a stat strip, an events-per-month chart with a table view, and a project list with a 32-week activity band per project.
- Selecting a project shows its purpose from `PROJECT_MAP.md`, where you left off, unchecked plan items, and one timeline of its 60 most recent events. Decisions, fixes, issues, attempts and notes are mixed by date instead of split by type, and superseded decisions are struck through. Each event type has its own glyph and label as well as a colour.
- Keyboard: `↑`/`↓` or `j`/`k` to select, `/` to filter, `Enter` for the full per-project view (now also `o`), `r` to refresh.
- The page makes no network requests. Removed the PyPI update check, share-on-X and GitHub star buttons, the PNG portfolio card, promotional links and the tokens-saved figures.

### Memory isolation

- Removed cross-project lessons. Every write used to copy library lessons into a machine-wide `global/` folder, tagged with the project's name, and `hm init`, `hm brief` and the `get_global_gotchas` MCP tool fed them to other projects. All of that is gone: `append_event` writes to the project's own log only. Also removed: the `global` command, the `--no-global` and `--global-tags` options of `hm init`, and the machine-wide cache of library names that stack detection kept.
- `global_memory.py` is now `stack.py` and only detects a project's stack, to pre-fill `PROJECT_MAP.md`.
- Refreshing an older `AI_INSTRUCTIONS.md` drops a `## Global Memory` section inherited from other projects instead of carrying it over.
- Each session is bound to one project. The MCP server process (one per Claude Code session) is bound at startup to the project folder it was started in, or else to the first project a call names. Every other project is then refused for reads and writes. The resolver no longer falls back to client roots, the machine-wide active project, or the only registered project.
- Removed `hm project use`; nothing reads the active project any more. `list_projects` shows only the bound project, or in an unbound session the project names without paths.

### Repo cleanup

- Removed the public-project material: `TUTORIAL.md`, `llms.txt`, `CITATION.cff`, `.github/FUNDING.yml`, `brand/` and `assets/readme/`. The older changelog is replaced by this file.
- Updated `README.md` and `SECURITY.md` to describe installation, project isolation and known limitations.
- `pyproject.toml`: new description, PyPI keywords, classifiers and project URLs removed, and the sdist file list updated.
- `tests/conftest.py`: imports `hivemind.mcp_server` from an empty temp folder before any test runs. `mcp_server` pins a project at import time by walking up from the current folder. When a checkout was nested in a folder with real project memory, the server could pin that parent and let tests write into it.
