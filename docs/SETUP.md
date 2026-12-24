# Setting up HiveMind

HiveMind gives your AI assistant a memory for each project: what the project
is for, how it is laid out, what was decided and what went wrong before. Your
assistant reads it at the start of every session, so you don't have to explain
the project again.

It works with Claude Code and Codex. The memory stays on your computer.

## 1. Install it (once per computer)

Clone or download this repository, open the HiveMind folder and double-click `scripts\install.cmd`.

Or run this in a terminal, from the HiveMind folder:

```
scripts\install.cmd
```

On a Mac or Linux: `sh scripts/install.sh`.

You need Python 3.10 or later. If the installer can't find one, it says
where to get it. The Microsoft Store version of Python doesn't work.

The installer asks one question:

```
Which AI assistant do you use?
  1  Claude Code  (found on this computer)
  2  Codex
  3  Both
Choose 1, 2 or 3 [1]:
```

Press Enter to take the suggestion. HiveMind remembers your answer and
connects itself to that assistant once, for all your projects. You don't
repeat this for each project.

If the installer says so, open a new terminal window afterwards.

## 2. Set up a project

In a terminal, go to your project's folder and run:

```
hm init
```

HiveMind shows what it is about to do and asks once: `Set it up? [Y/n]`.
Press Enter. It then:

- creates the project's memory folder, `.hivemind/`
- reads the project's files (the README, settings files, the folder layout,
  recent git history) and writes a first description of the project
- makes sure your AI assistant is connected (if HiveMind hasn't asked which
  assistant you use yet, it asks now)
- moves Claude Code's own memory of the project into the project (see below)

`hm init --yes` does the same without asking anything. Running `hm init`
again later is safe: it keeps what is there.

### Claude Code's own memory

Claude Code keeps notes of its own about each folder you use it in. Normally
they sit in your user folder, under `.claude\projects`. In a HiveMind
project they move into the project, next to the rest of its memory:

- `hm init` tells Claude Code to keep them in `.hivemind\claude-memory`. It
  writes that one setting into `.claude\settings.local.json` in the project
  and leaves anything else in that file alone. Claude Code uses the new place
  from its next session.
- What Claude Code already knew about the folder is copied there, so it
  doesn't start from nothing. The originals in your user folder stay where
  they are; HiveMind never changes anything in `.claude\projects`.
- Everything Claude saves there also becomes part of HiveMind's memory: right
  away while you work, and at the start of each session. You don't approve
  anything. Other assistants, such as Codex, see these notes too.
- `.claude\settings.local.json` is kept out of git. If git doesn't already
  ignore it, HiveMind adds a line to the repository's `.git\info\exclude`,
  a file git never commits, so your team's files are not changed. If that
  settings file is already committed to git, HiveMind leaves it alone.
- If you set your own place for Claude Code's memory, HiveMind leaves it.
- Folders where you haven't run `hm init` are not touched. Claude Code keeps
  its memory there as before, and a later `hm init` brings it in.

To forget one of these notes, `hm forget <id>` also deletes the file it came
from, so Claude doesn't bring it back.

To keep Claude Code's memory where it was: `hm init --skip
claude-memory-redirect` in a new project, or `hm hooks set claude_memory off`
in a project already set up (add `--machine` for every project).
`hm hooks set claude_memory on` turns it back on.

## 3. Read the checklist

`hm init` ends with a checklist like this:

```
  ✓ Memory          .hivemind/ (stays on this machine)
  ✓ Project context purpose from README.md, 8 folders, 20 commits
  ✓ Claude memory   in .hivemind/claude-memory, added to HiveMind
  ✓ Claude Code     connected (all projects)
  – Codex           not chosen
  ✓ Hooks           installed
  ○ First AI pass   not done yet
```

✓ done, ○ still to do, ✗ needs fixing, – doesn't apply. Some terminals show
`+`, `o`, `x` and `-` instead.

What each line means:

- **Memory**: the project's memory folder exists. "stays on this machine"
  means git ignores it, so it is not pushed with your code.
- **Older memory**: only shown if the project had memory from an older
  version of HiveMind. It was moved over; the number says how many entries
  were kept.
- **Project context**: what HiveMind found on its own: where it took the
  project's purpose from (for example README.md), how many folders it mapped
  and how many recent commits it read.
- **Claude memory**: where Claude Code keeps its own memory of this project.
  "in .hivemind/claude-memory" is what you want. "points into a folder that
  moved" means the project folder was moved or copied: run hm setup (the next
  session in the folder also fixes it). "kept where your settings say" and
  "turned off" are your own choices, shown for information.
- **Claude Code** and **Codex**: "connected (all projects)" means HiveMind is
  there in every project you open with that assistant. "not chosen" means you
  said you don't use it.
- **Hooks**: small helpers your assistant runs by itself. Each conversation
  starts with a short brief of the project, before it edits a file
  HiveMind tells it what went wrong with that file before, and before it
  searches the code HiveMind points it at the code map. "out of date"
  means an older version installed them: run hm setup.
- **First AI pass**: your assistant hasn't read the project yet. See step 4.

A line that needs you says what to run. "run hm setup" fixes the connection
lines and leaves your projects' memory alone; "run hm init" means run
`hm init` in the project's folder.

## 4. Your first session

While the first AI pass is still to do, `hm init` prints a message for you.
Open your assistant in the project's folder and paste it as your first
message:

```
Set up HiveMind for this project: read the README and the main files, write the project's purpose in .hivemind/purpose.md, record the key decisions, then finish the HiveMind setup.
```

In Codex, the message starts with `Start with the hivemind start_session tool.`
and goes on the same way.

The assistant writes what the project is for, records the key decisions
and marks the setup as finished. The code map needs nothing from you: HiveMind
builds it from the code. After that, work as usual: the assistant reads the
memory when a session starts and adds to it as you go.

## 5. Check on it any time

- `hm check`: run it in a project's folder. It shows the same checklist and
  says what to do next.
- `hm dashboard`: opens a page in your browser with all your projects'
  memory. It runs only on your computer. Press Ctrl+C in the terminal to
  close it.

## Changing things

- **Update HiveMind**: close Claude Code and Codex, then run
  `scripts\install.cmd` again (on a Mac or Linux, `sh scripts/install.sh`).
  There is nothing to do in each project. The next session in a project
  brings its setup up to date by itself: the Claude Code memory setting and
  HiveMind's rules file. `hm setup`, which the installer runs, does the same
  for all your projects at once, with one line each.
- **Use another assistant**: `hm setup --agent codex` (or `claude-code`, or
  `both`). HiveMind remembers the new answer.
- **Another AI tool** (Cursor, Claude Desktop): `hm setup --print-config`
  prints the settings to paste into that tool. It changes nothing.
- **Stop using HiveMind in one project**: run `hm init --undo` in that folder.
  It asks first, then disconnects the project and deletes its memory,
  including what Claude Code saved in `.hivemind\claude-memory`. Claude Code
  goes back to keeping its memory in your user folder.
- **Disconnect HiveMind from your assistants on this computer**:
  `hm setup --remove`. Every project's memory is kept, and `hm setup`
  connects it again. Claude Code goes back to keeping its memory in your user
  folder for every project. That folder holds only what it knew before
  HiveMind; what it saved since stays in each project's
  `.hivemind\claude-memory`.
- **Uninstall HiveMind**: run `scripts\install.cmd --uninstall` (on a Mac or
  Linux, `sh scripts/install.sh --uninstall`). It runs `hm setup --remove`
  first, so the same applies. Project memory is kept.

## Questions

**Where is my memory?**
In each project's own folder, in `.hivemind/`, Claude Code's own notes about
the project included. Your user folder also has a `.hivemind` folder: it
lists your projects and remembers which assistant you use. Project memory stays in each project. Sessions outside a project can also keep
scratch memory and Claude Code notes in your user folder; see [SECURITY.md](../SECURITY.md).

**Does anything leave my computer?**
HiveMind sends nothing anywhere: it makes no internet connections and tracks
nothing. Your AI assistant works as it always does: what it reads, the memory
included, is part of its conversation with its provider, like any file it
opens. If you set a project up with `hm init --share`, part of the memory is
committed to git and goes wherever you push the code.

**Can another project see this memory?**
HiveMind's normal memory tools are bound to one project per session. In Claude
Code, the separate `read_across` tool can read another project's memory after
an explicit permission prompt. Scratch memory is shared by sessions outside
projects. An assistant's other file and shell tools can still read whatever
the operating system permits; HiveMind does not sandbox them.

To work on another project, start a new session in that project's folder. In
Claude Code, a session started outside any project can also begin a prompt
with `#` and the project's name; `#?` lists your projects. To switch again,
type `/clear` first. See [SECURITY.md](../SECURITY.md) for the full limits.
