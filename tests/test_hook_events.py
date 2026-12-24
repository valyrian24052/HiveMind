"""The Claude Code hook events: brief, #name, activity, Stop and SessionEnd.

Every payload below has the shape Claude Code sends on stdin: `session_id`,
`cwd` and `hook_event_name`, plus the event's own fields.
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from hivemind import edit_hook, hook_config, hook_events, session_brief, session_marker
from hivemind.commands import note
from hivemind.storage import INSTRUCTIONS_VERSION, initialize

# ── payloads, as Claude Code sends them ─────────────────────────────────


def base(event: str, cwd: Path, session: str) -> dict[str, object]:
    return {"session_id": session, "transcript_path": "/t/x.jsonl", "cwd": str(cwd),
            "permission_mode": "default", "hook_event_name": event}


def session_start(cwd: Path, session: str = "s1", source: str = "startup") -> dict[str, object]:
    return {**base("SessionStart", cwd, session), "source": source}


def prompt(cwd: Path, text: str, session: str = "s1") -> dict[str, object]:
    return {**base("UserPromptSubmit", cwd, session), "prompt": text}


TOOL_INPUTS = {
    "Edit": lambda p: {"file_path": str(p), "old_string": "x", "new_string": "y"},
    "Write": lambda p: {"file_path": str(p), "content": "x = 2\n"},
    "MultiEdit": lambda p: {"file_path": str(p), "edits": [{"old_string": "x", "new_string": "y"}]},
    "NotebookEdit": lambda p: {"notebook_path": str(p), "new_source": "print(1)"},
}


def pre_edit(cwd: Path, path: Path, session: str = "s1") -> dict[str, object]:
    return {**base("PreToolUse", cwd, session), "tool_name": "Edit", "tool_input": TOOL_INPUTS["Edit"](path)}


def post_edit(cwd: Path, path: Path, session: str = "s1", tool: str = "Edit") -> dict[str, object]:
    return {**base("PostToolUse", cwd, session), "tool_name": tool,
            "tool_input": TOOL_INPUTS[tool](path), "tool_response": {"success": True}}


def stop(cwd: Path, session: str = "s1", active: bool = False) -> dict[str, object]:
    return {**base("Stop", cwd, session), "stop_hook_active": active}


def session_end(cwd: Path, session: str = "s1", reason: str = "clear") -> dict[str, object]:
    return {**base("SessionEnd", cwd, session), "reason": reason}


# ── projects ────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _temp_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The edit lessons keep per-session state in the temp folder.
    folder = tmp_path / "tmp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))


def write_events(root: Path, *events: dict[str, object]) -> None:
    """Append events as the write tools do, without their git call per event
    (about a second each on a busy Windows machine)."""
    with (root / ".hivemind" / "events.jsonl").open("a", encoding="utf-8") as out:
        out.writelines(json.dumps(event) + "\n" for event in events)


def record(root: Path, summary: str) -> None:
    write_events(root, {"id": f"evt_{abs(hash(summary))}", "type": "note", "summary": summary,
                        "timestamp": "2026-12-19T10:00:00Z"})


# Workflow rules in the shape and size of the packaged ones (about 1,100
# characters). The tests write them rather than depend on the template. They
# carry the current marker: an older one is refreshed at session start.
RULES = f"""# HiveMind rules

<!-- hivemind-instructions: {INSTRUCTIONS_VERSION} -->

- One project per conversation. Never put one project's details in another project's memory.
- Find your way with the memory summary and the project map before searching the code.
- Before changing a file, check its history with precheck_file(file_path), unless the session opened with a HiveMind brief.
- Record work as it happens, one short, specific line each:
  - a bug, as soon as you find it: log_issue(summary, location)
  - each fix attempt, failed ones too: record_attempt(summary, outcome, issue_id)
  - a confirmed fix: record_fix(summary, issue_id)
  - a design choice: add_decision(summary), with supersedes="<old event id>" when it replaces one
  - a gotcha or setup detail: add_note(summary)
- Never record passwords, keys or personal data.
- Edit `.hivemind/purpose.md` and `.hivemind/plan.md` directly; the tools write the other files.
- Without the HiveMind tools, use the `hm` command (`hm <command> --help` shows how).
"""


def make_project(parent: Path, name: str, marker: str) -> Path:
    root = parent / name
    (root / "src").mkdir(parents=True)
    for file in ("a.py", "b.py", "c.py", "d.py", "e.py"):
        (root / "src" / file).write_text("x = 1\n", encoding="utf-8")
    initialize(root)  # also registers it
    (root / ".hivemind" / "AI_INSTRUCTIONS.md").write_text(RULES, encoding="utf-8")
    write_events(
        root,
        {"id": "evt_1", "type": "issue", "issue_id": "0001", "summary": f"{marker} bug",
         "location": "src/a.py", "timestamp": "2026-12-01T10:00:00Z"},
        {"id": "evt_2", "type": "attempt", "issue_id": "0001", "outcome": "failed",
         "summary": f"{marker} attempt", "timestamp": "2026-12-02T10:00:00Z"},
        {"id": "evt_3", "type": "decision", "summary": f"{marker} decision",
         "location": "src/a.py", "timestamp": "2026-12-03T10:00:00Z"},
        {"id": "evt_4", "type": "note", "summary": f"{marker} note", "timestamp": "2026-12-04T10:00:00Z"},
    )
    return root


@pytest.fixture
def alpha(tmp_path: Path) -> Path:
    return make_project(tmp_path, "alpha", "ALPHA-SECRET")


@pytest.fixture
def beta(tmp_path: Path) -> Path:
    return make_project(tmp_path, "beta", "BETA-SECRET")


@pytest.fixture
def lobby(tmp_path: Path) -> Path:
    """A folder that belongs to no project, like Documents."""
    folder = tmp_path / "lobby"
    folder.mkdir()
    return folder


def context_of(output: str, event: str) -> str:
    assert output, "the hook said nothing"
    parsed = json.loads(output)["hookSpecificOutput"]
    assert parsed["hookEventName"] == event
    return parsed["additionalContext"]


def blocked(output: str) -> str:
    parsed = json.loads(output)
    assert parsed["decision"] == "block"
    assert "hookSpecificOutput" not in parsed
    return parsed["reason"]


def events_bytes(root: Path) -> bytes:
    return (root / ".hivemind" / "events.jsonl").read_bytes()


# ── SessionStart: the brief ─────────────────────────────────────────────


def test_brief_holds_the_projects_memory(alpha: Path) -> None:
    from hivemind import cold_start

    (alpha / ".hivemind" / "plan.md").write_text(
        "# alpha\n\n## Ideas\n- someday cache\n\n## Active plans\n- [ ] ship the exporter\n"
        "- [x] finished item\n\n## Next\n- review the exporter\n\n## Shipped\n- v1 shipped\n",
        encoding="utf-8",
    )
    cold_start.write_setup(alpha, {"status": "pending", "seeded": {}})

    brief = context_of(edit_hook.run(session_start(alpha)), "SessionStart")

    assert brief.splitlines()[0] == "HiveMind brief for alpha"
    assert "replaces start_session" in brief
    for expected in ("#0001 ALPHA-SECRET bug [src/a.py] (1 try so far)", "ALPHA-SECRET decision",
                     "ALPHA-SECRET note", "ship the exporter", "review the exporter",
                     "HiveMind setup is not finished", "## Purpose"):
        assert expected in brief
    for left_out in ("finished item", "someday cache", "v1 shipped"):
        assert left_out not in brief

    cold_start.complete_setup(alpha, "filled the map")
    assert "HiveMind setup is not finished" not in edit_hook.run(session_start(alpha))


def test_brief_takes_the_purpose_from_purpose_md(alpha: Path) -> None:
    (alpha / ".hivemind" / "purpose.md").write_text(
        "# Purpose — alpha\n\nComputes list prices for retail.\n",
        encoding="utf-8",
    )

    assert "Computes list prices for retail." in context_of(edit_hook.run(session_start(alpha)), "SessionStart")


@pytest.mark.parametrize("source", ["startup", "resume", "clear", "compact"])
def test_every_session_start_gets_the_brief(alpha: Path, source: str) -> None:
    out = edit_hook.run(session_start(alpha, source=source))

    assert context_of(out, "SessionStart").startswith("HiveMind brief for alpha")


def test_the_brief_is_capped(alpha: Path) -> None:
    long = "z" * 400
    for n in range(60):
        write_events(
            alpha,
            {"id": f"evt_i{n}", "type": "issue", "issue_id": f"{n + 2:04d}", "summary": f"issue {n} {long}",
             "location": f"src/very/long/path/{n}/" + "p" * 80 + ".py", "timestamp": "2026-12-05T10:00:00Z"},
            {"id": f"evt_d{n}", "type": "decision", "summary": f"decision {n} {long}",
             "timestamp": "2026-12-05T10:00:00Z"},
        )
    (alpha / ".hivemind" / "plan.md").write_text(
        "## Active plans\n" + "".join(f"- [ ] plan item {n} {long}\n" for n in range(40)),
        encoding="utf-8",
    )

    brief = context_of(edit_hook.run(session_start(alpha)), "SessionStart")

    assert len(brief) <= 6000
    assert brief.startswith("HiveMind brief for alpha")
    assert "issue 59" in brief  # the newest open issue always stays
    assert "more open" in brief


def test_the_brief_opens_with_the_rules_start_session_returns(alpha: Path) -> None:
    from hivemind.session_start import build_session_start, rules

    brief = context_of(edit_hook.run(session_start(alpha)), "SessionStart")

    assert rules(alpha) == RULES.strip()
    assert rules(alpha) in build_session_start(alpha)
    header, intro, blank, *rest = brief.splitlines()
    assert header == "HiveMind brief for alpha" and "replaces start_session" in intro and blank == ""
    assert "\n".join(rest).startswith(RULES.strip() + "\n\n")


def test_the_rules_stay_whole_when_the_memory_is_long(alpha: Path) -> None:
    """The rules come first and whole; the memory gives way to stay in the cap."""
    from hivemind import cold_start

    long = "z" * 400
    cold_start.write_setup(alpha, {"status": "pending", "seeded": {"git": 120, "adr": 4, "agent-docs": 1}})
    memory = alpha / ".hivemind"
    (memory / "purpose.md").write_text(
        "# Purpose — alpha\n\n" + "Prices retail lists. " * 60 + "\n",
        encoding="utf-8",
    )
    (memory / "summary.md").write_text(
        "# alpha\n\n## Notes\n" + "".join(f"- remembered {n} {long}\n" for n in range(300)), encoding="utf-8"
    )
    for n in range(80):
        write_events(
            alpha,
            {"id": f"evt_i{n}", "type": "issue", "issue_id": f"{n + 2:04d}", "summary": f"issue {n} {long}",
             "location": "src/" + "p" * 80 + ".py", "timestamp": "2026-12-05T10:00:00Z"},
            {"id": f"evt_d{n}", "type": "decision", "summary": f"decision {n} {long}",
             "timestamp": "2026-12-05T10:00:00Z"},
            {"id": f"evt_n{n}", "type": "note", "summary": f"note {n} {long}", "timestamp": "2026-12-05T10:00:00Z"},
        )
    (memory / "plan.md").write_text(
        "## Active plans\n" + "".join(f"- [ ] plan item {n} {long}\n" for n in range(60)), encoding="utf-8"
    )

    brief = context_of(edit_hook.run(session_start(alpha)), "SessionStart")

    assert len(brief) <= 6000
    assert brief.splitlines()[0] == "HiveMind brief for alpha"
    assert RULES.strip() in brief
    assert brief.index(RULES.strip()) < brief.index("HiveMind setup is not finished") < brief.index("## Purpose")
    assert "replaces start_session" in brief and session_brief.RULES_CUT not in brief
    assert "issue 79" in brief and "more open" in brief


def test_rules_too_long_for_the_brief_are_cut_between_two_rules(alpha: Path) -> None:
    """A long rules file (the project's own, at the current version, so it is
    kept): whole rules only, then start_session."""
    long_rules = f"# Our rules\n\n<!-- hivemind-instructions: {INSTRUCTIONS_VERSION} -->\n\n" + "".join(
        f"- Rule {n}: {'r' * 150}\n  - detail of rule {n}: {'d' * 60}\n" for n in range(40)
    )
    (alpha / ".hivemind" / "AI_INSTRUCTIONS.md").write_text(long_rules, encoding="utf-8")

    brief = context_of(edit_hook.run(session_start(alpha)), "SessionStart")

    assert len(brief) <= 6000
    assert brief.splitlines()[0] == "HiveMind brief for alpha"
    assert "call start_session once before you start" in brief
    assert "replaces start_session" not in brief
    last = max(n for n in range(40) if f"- Rule {n}: " in brief)
    assert 0 < last < 39
    # The last rule kept comes with its detail line, then the pointer.
    assert f"  - detail of rule {last}: {'d' * 60}\n\n{session_brief.RULES_CUT}" in brief
    assert "ALPHA-SECRET bug" in brief


def test_a_cut_never_splits_a_rule_its_code_block_or_its_list() -> None:
    text = (
        "# Rules\n\n"
        "- First rule.\n"
        "  More about the first rule.\n\n"
        "Run this before you commit:\n\n"
        "```\n"
        "- not a rule: part of the command\n"
        "\n"
        "hm precheck\n"
        "```\n\n"
        "## Steps\n\n"
        "Step 1, then:\n"
        "- step one\n"
        "- step two\n"
    )
    whole = session_brief.whole_rules
    through_step_one = text[: text.index("\n- step two")]
    through_code = text[: text.index("\n\n## Steps")]
    first_rule = text[: text.index("\n\nRun this")]

    assert whole(text, len(text)) == text
    assert whole(text, len(text) - 1) == through_step_one
    # "Step 1, then:" never stays without its steps, nor "## Steps" alone.
    assert whole(text, len(through_step_one) - 1) == through_code
    # The code block goes whole or not at all.
    assert whole(text, len(through_code) - 1) == first_rule
    assert whole(text, len(first_rule) - 1) == ""


def test_with_the_edit_check_off_the_brief_asks_for_precheck_file(alpha: Path) -> None:
    assert session_brief.EDIT_CHECK_OFF not in context_of(edit_hook.run(session_start(alpha)), "SessionStart")

    hook_config.write_setting(hook_config.project_config(alpha), "edit_lessons", False)
    brief = context_of(edit_hook.run(session_start(alpha, session="s2")), "SessionStart")

    assert brief.index(RULES.strip()) < brief.index(session_brief.EDIT_CHECK_OFF)


def test_outside_project_folders_no_memory_only_the_question(alpha: Path, lobby: Path) -> None:
    """No project's memory, only: which project is this for? Names, no paths."""
    notice = context_of(edit_hook.run(session_start(lobby)), "SessionStart")

    assert "no project yet" in notice and "alpha" in notice
    assert "scratch memory" in notice and "Ask only once" in notice
    assert "add_note" in notice and "share" in notice  # record as you go; it is not per conversation
    assert "HiveMind brief" not in notice and "ALPHA-SECRET" not in notice
    assert str(alpha) not in notice


def test_with_the_brief_off_no_question_is_asked(alpha: Path, lobby: Path) -> None:
    hook_config.write_setting(hook_config.machine_config(), "session_brief", False)

    assert edit_hook.run(session_start(lobby)) == ""


def test_with_the_brief_off_the_one_line_pointer_remains(alpha: Path) -> None:
    hook_config.write_setting(hook_config.project_config(alpha), "session_brief", False)

    line = context_of(edit_hook.run(session_start(alpha)), "SessionStart")

    assert "'alpha'" in line and "start_session" in line
    assert "ALPHA-SECRET" not in line


def test_the_brief_holds_only_the_bound_projects_memory(alpha: Path, beta: Path, lobby: Path) -> None:
    session_marker.bind("s1", alpha)

    brief = context_of(edit_hook.run(session_start(lobby, source="resume")), "SessionStart")

    assert "HiveMind brief for alpha" in brief and "ALPHA-SECRET" in brief
    assert "BETA-SECRET" not in brief and "beta" not in brief.lower()


def test_a_binding_to_another_project_gets_no_memory_in_a_project_folder(alpha: Path, beta: Path) -> None:
    """`claude --resume` of a conversation bound to alpha, started in beta's
    folder. The conversation already holds alpha's memory and the MCP server
    is pinned to beta there: the hooks give neither, and do not name beta."""
    session_marker.bind("s1", alpha)

    notice = context_of(edit_hook.run(session_start(beta, source="resume")), "SessionStart")

    assert "HiveMind brief" not in notice
    assert "works on alpha" in notice and "another HiveMind project" in notice
    assert "ALPHA-SECRET" not in notice and "BETA-SECRET" not in notice
    assert "beta" not in notice.lower()


# ── UserPromptSubmit: #name and #? ──────────────────────────────────────


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch):
    """An unpinned MCP server serving conversation s1."""
    import hivemind.mcp_server as module

    monkeypatch.setattr(module, "_ENV_SESSION", "s1")
    monkeypatch.setattr(module, "_ANCESTORS", [])
    return module


def test_hash_name_binds_the_conversation_the_server_follows(alpha: Path, beta: Path, lobby: Path, server) -> None:
    assert "No project is loaded" in server.list_projects()  # seen unbound first

    context = context_of(edit_hook.run(prompt(lobby, "#beta fix the login bug")), "UserPromptSubmit")

    assert 'project="beta"' in context
    assert "HiveMind brief for beta" in context and "BETA-SECRET" in context
    assert "ALPHA-SECRET" not in context
    assert session_marker.bound_project("s1") == beta.resolve()
    assert "→ beta" in server.add_note(summary="noted without naming the project")
    assert b"noted without naming" in events_bytes(beta)
    assert b"noted without naming" not in events_bytes(alpha)


def test_hash_name_accepts_any_case_and_trailing_punctuation(alpha: Path, beta: Path, lobby: Path) -> None:
    assert context_of(edit_hook.run(prompt(lobby, "  #Beta, please look")), "UserPromptSubmit")
    assert session_marker.bound_project("s1") == beta.resolve()


def test_hash_question_shows_the_names_to_the_user_only(alpha: Path, beta: Path, lobby: Path, tmp_path: Path) -> None:
    reason = blocked(edit_hook.run(prompt(lobby, "#?")))

    assert "alpha" in reason and "beta" in reason
    assert str(tmp_path) not in reason and "\\" not in reason
    assert "#name" in reason
    assert session_marker.bound_project("s1") is None


def test_hash_question_with_no_projects(lobby: Path) -> None:
    assert "no HiveMind projects yet" in blocked(edit_hook.run(prompt(lobby, "#?")))


def test_a_typo_of_a_name_is_blocked_with_a_suggestion(alpha: Path, beta: Path, lobby: Path) -> None:
    assert blocked(edit_hook.run(prompt(lobby, "#bta hi"))) == "No project named bta. Did you mean #beta?"
    assert session_marker.bound_project("s1") is None


@pytest.mark.parametrize("text", ["#zzzz", "#todo tidy the imports", "#urgent: the build fails"])
def test_a_word_like_no_project_goes_to_claude(alpha: Path, beta: Path, lobby: Path, text: str) -> None:
    assert edit_hook.run(prompt(lobby, text)) == ""
    assert edit_hook.run(prompt(alpha, text)) == ""  # in a project's folder too
    session_marker.bind("s2", alpha)
    assert edit_hook.run(prompt(lobby, text, session="s2")) == ""  # and once bound
    assert session_marker.bound_project("s1") is None


def test_the_start_of_one_name_binds_like_the_name(alpha: Path, beta: Path, lobby: Path) -> None:
    context = context_of(edit_hook.run(prompt(lobby, "#BET look at the login bug")), "UserPromptSubmit")

    assert 'project="beta"' in context and "BETA-SECRET" in context
    assert "ALPHA-SECRET" not in context
    assert session_marker.bound_project("s1") == beta.resolve()


def test_the_start_of_an_alias_binds_too(alpha: Path, beta: Path, lobby: Path) -> None:
    from hivemind.project_registry import set_alias

    set_alias("beta", "payments")
    context = context_of(edit_hook.run(prompt(lobby, "#pay go")), "UserPromptSubmit")

    assert "BETA-SECRET" in context
    assert session_marker.bound_project("s1") == beta.resolve()


def test_a_start_two_names_share_binds_neither(alpha: Path, beta: Path, tmp_path: Path, lobby: Path) -> None:
    make_project(tmp_path, "betamax", "BETAMAX-SECRET")

    reason = blocked(edit_hook.run(prompt(lobby, "#bet hi")))

    assert reason == "#bet could be beta or betamax. Type more of the name."
    assert session_marker.bound_project("s1") is None
    assert "BETA-SECRET" in context_of(edit_hook.run(prompt(lobby, "#beta hi")), "UserPromptSubmit")


@pytest.mark.parametrize("text", ["#be hi", "#a", "#include <stdio.h>", "#import os"])
def test_a_start_too_short_or_like_code_binds_nothing(lobby: Path, tmp_path: Path, text: str) -> None:
    make_project(tmp_path, "beta", "BETA-SECRET")
    make_project(tmp_path, "alpha", "ALPHA-SECRET")
    make_project(tmp_path, "include-tools", "TOOLS-SECRET")

    output = edit_hook.run(prompt(lobby, text))

    assert "SECRET" not in output
    assert session_marker.bound_project("s1") is None


def test_the_start_of_another_projects_name_is_refused_in_a_project_folder(alpha: Path, beta: Path) -> None:
    reason = blocked(edit_hook.run(prompt(alpha, "#bet what is open?")))

    assert "one folder, one project" in reason
    assert session_marker.bound_project("s1") is None
    assert 'project="alpha"' in context_of(edit_hook.run(prompt(alpha, "#alp go")), "UserPromptSubmit")


def test_a_project_folder_refuses_another_project(alpha: Path, beta: Path, tmp_path: Path) -> None:
    reason = blocked(edit_hook.run(prompt(alpha / "src", "#beta what is open?")))

    assert "one folder, one project" in reason
    assert "alpha" in reason and "beta" in reason
    assert str(tmp_path) not in reason
    assert session_marker.bound_project("s1") is None
    assert blocked(edit_hook.run(prompt(alpha, "#bta"))) == (
        "No project named bta. Did you mean #beta? This folder belongs to alpha."
    )
    assert 'project="alpha"' in context_of(edit_hook.run(prompt(alpha, "#alpha go")), "UserPromptSubmit")


def test_a_bound_conversation_refuses_a_second_project(alpha: Path, beta: Path, lobby: Path) -> None:
    session_marker.bind("s1", alpha)

    assert "/clear" in blocked(edit_hook.run(prompt(lobby, "#beta")))
    assert session_marker.bound_project("s1") == alpha
    context = context_of(edit_hook.run(prompt(lobby, "#alpha again")), "UserPromptSubmit")
    assert 'project="alpha"' in context and "HiveMind brief" not in context


@pytest.mark.parametrize("text", [
    "fix the bug", "# A heading", "#0042 still fails", "#include <stdio.h>", "see #beta later", "",
])
def test_other_prompts_pass_untouched(alpha: Path, beta: Path, lobby: Path, text: str) -> None:
    assert edit_hook.run(prompt(lobby, text)) == ""
    assert session_marker.bound_project("s1") is None


def test_a_project_whose_memory_is_gone_is_refused(alpha: Path, beta: Path, lobby: Path) -> None:
    import shutil

    shutil.rmtree(beta / ".hivemind")

    assert "hm init" in blocked(edit_hook.run(prompt(lobby, "#beta")))
    assert session_marker.bound_project("s1") is None


def test_prompt_select_off_leaves_prompts_alone(alpha: Path, beta: Path, lobby: Path) -> None:
    hook_config.write_setting(hook_config.machine_config(), "prompt_select", False)

    assert edit_hook.run(prompt(lobby, "#beta")) == ""
    assert edit_hook.run(prompt(lobby, "#?")) == ""
    assert session_marker.bound_project("s1") is None


# ── PostToolUse: activity ───────────────────────────────────────────────


def logged(session: str = "s1") -> list[str]:
    path = hook_events.files_path(session)
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def test_post_tool_use_notes_the_projects_files_silently(alpha: Path, beta: Path) -> None:
    edit_hook.run(session_start(alpha))
    for tool, file in (("Edit", "a.py"), ("Write", "b.py"), ("MultiEdit", "c.py"), ("NotebookEdit", "d.py")):
        assert edit_hook.run(post_edit(alpha, alpha / "src" / file, tool=tool)) == ""
    edit_hook.run(post_edit(alpha, beta / "src" / "a.py"))          # another project's file
    edit_hook.run(post_edit(alpha, alpha / ".hivemind" / "plan.md"))  # memory, not work

    assert logged() == ["src/a.py", "src/b.py", "src/c.py", "src/d.py"]
    state = json.loads(hook_events.activity_path("s1").read_text(encoding="utf-8"))
    assert Path(state["project"]) == alpha.resolve()
    assert b"src/b.py" not in events_bytes(alpha)  # never in the event log


def test_activity_starts_on_the_first_edit_without_a_session_start(alpha: Path) -> None:
    edit_hook.run(post_edit(alpha, alpha / "src" / "a.py"))

    assert logged() == ["src/a.py"]


def test_no_project_no_activity(alpha: Path, lobby: Path) -> None:
    edit_hook.run(post_edit(lobby, alpha / "src" / "a.py"))

    assert logged() == []


def test_activity_off_notes_nothing(alpha: Path) -> None:
    hook_config.write_setting(hook_config.project_config(alpha), "activity", False)
    edit_hook.run(session_start(alpha))
    edit_hook.run(post_edit(alpha, alpha / "src" / "a.py"))

    assert logged() == []
    assert edit_hook.run(stop(alpha)) == ""


def run_main(payload: dict[str, object], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> str:
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode())))
    edit_hook.main()
    captured = capsys.readouterr()
    assert captured.err == ""
    return captured.out


def test_activity_never_fails_loudly(alpha: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                     capsys: pytest.CaptureFixture[str]) -> None:
    broken = tmp_path / "not-a-folder"
    broken.write_text("a file where HiveMind's folder belongs", encoding="utf-8")
    monkeypatch.setenv("HIVEMIND_HOME", str(broken))

    for payload in (post_edit(alpha, alpha / "src" / "a.py"), stop(alpha), session_end(alpha)):
        assert run_main(payload, monkeypatch, capsys) == ""


# ── Stop: a reminder when the conversation goes on without a record ─────


def test_stop_reminds_at_once_then_after_a_gap(alpha: Path) -> None:
    edit_hook.run(session_start(alpha))
    edit_hook.run(post_edit(alpha, alpha / "src" / "a.py"))
    edit_hook.run(post_edit(alpha, alpha / "src" / "b.py", tool="Write"))
    edit_hook.run(post_edit(alpha, alpha / "src" / "a.py"))

    reason = blocked(edit_hook.run(stop(alpha)))

    assert reason == (
        "HiveMind: you changed 2 files (src/a.py, src/b.py) and nothing is recorded yet. Before "
        "you finish, record what is worth keeping: a plan or its progress in .hivemind/plan.md, "
        "decisions with add_decision, bugs and fixes with log_issue and record_fix, gotchas with "
        "add_note. If nothing is worth keeping, just finish."
    )
    assert edit_hook.run(stop(alpha, active=True)) == ""  # Claude finishing after the reminder
    edit_hook.run(post_edit(alpha, alpha / "src" / "c.py"))
    assert edit_hook.run(stop(alpha)) == ""  # not again straight away
    edit_hook.run(post_edit(alpha, alpha / "src" / "d.py"))
    reason = blocked(edit_hook.run(stop(alpha)))  # EDIT_GAP replies of unrecorded edits
    assert "you changed 2 files (src/c.py, src/d.py)" in reason


def test_a_record_starts_the_count_again(alpha: Path) -> None:
    edit_hook.run(session_start(alpha))
    edit_hook.run(post_edit(alpha, alpha / "src" / "a.py"))
    assert blocked(edit_hook.run(stop(alpha)))
    for file in ("b.py", "c.py"):
        edit_hook.run(post_edit(alpha, alpha / "src" / file))
        assert edit_hook.run(stop(alpha)) == ""
    record(alpha, "the cache key includes the locale")
    edit_hook.run(post_edit(alpha, alpha / "src" / "d.py"))
    assert edit_hook.run(stop(alpha)) == ""  # recorded this reply
    for file in ("e.py", "f.py"):
        edit_hook.run(post_edit(alpha, alpha / "src" / file))
        assert edit_hook.run(stop(alpha)) == ""
    edit_hook.run(post_edit(alpha, alpha / "src" / "g.py"))
    assert "you changed 3 files (src/e.py, src/f.py, src/g.py)" in blocked(edit_hook.run(stop(alpha)))


def test_a_talk_without_edits_is_reminded_after_talk_gap(alpha: Path) -> None:
    edit_hook.run(session_start(alpha))
    for _ in range(hook_events.TALK_GAP - 1):
        assert edit_hook.run(stop(alpha)) == ""

    reason = blocked(edit_hook.run(stop(alpha)))

    assert reason.startswith(f"HiveMind: {hook_events.TALK_GAP} replies without a record. If a plan,")
    assert reason.endswith("If nothing did, just finish.")
    assert edit_hook.run(stop(alpha, active=True)) == ""
    assert edit_hook.run(stop(alpha)) == ""  # the count starts again


def test_editing_the_plan_or_the_purpose_counts_as_recording(alpha: Path) -> None:
    edit_hook.run(session_start(alpha))
    edit_hook.run(post_edit(alpha, alpha / "src" / "a.py"))
    edit_hook.run(post_edit(alpha, alpha / ".hivemind" / "plan.md"))
    assert edit_hook.run(stop(alpha)) == ""

    for _ in range(hook_events.TALK_GAP - 1):
        assert edit_hook.run(stop(alpha)) == ""
    edit_hook.run(post_edit(alpha, alpha / ".hivemind" / "purpose.md"))
    assert edit_hook.run(stop(alpha)) == ""


# Looking through the project: what the code taught may be missing from memory.


class Transcript:
    """A conversation's transcript, written in Claude Code's shape."""

    def __init__(self, path: Path, cwd: Path) -> None:
        self.path, self.cwd, self.count = path, cwd, 0

    def _write(self, kind: str, item: dict[str, object]) -> None:
        entry = {"type": kind, "cwd": str(self.cwd), "message": {"role": kind, "content": [item]}}
        with self.path.open("a", encoding="utf-8") as out:
            out.write(json.dumps(entry) + "\n")

    def tool(self, name: str, **given: object) -> str:
        self.count += 1
        tool_id = f"toolu_{self.count}"
        self._write("assistant", {"type": "tool_use", "id": tool_id, "name": name, "input": given})
        return tool_id

    def result(self, tool_id: str, text: str) -> None:
        self._write("user", {"type": "tool_result", "tool_use_id": tool_id,
                             "content": [{"type": "text", "text": text}]})

    def search(self, query: str, found: bool = False) -> None:
        tool_id = self.tool("mcp__hivemind__search_events", query=query)
        self.result(tool_id, f"Found 1 match(es) for '{query}':" if found else f"No events match '{query}'.")

    def payload(self, made: dict[str, object]) -> dict[str, object]:
        return {**made, "transcript_path": str(self.path)}


@pytest.fixture
def talk(alpha: Path, tmp_path: Path) -> Transcript:
    return Transcript(tmp_path / "transcript.jsonl", alpha)


def test_looking_through_the_project_is_reminded_at_once_then_after_a_gap(alpha: Path, talk: Transcript) -> None:
    edit_hook.run(talk.payload(session_start(alpha)))
    talk.search("claim status code")
    talk.tool("Read", file_path=str(alpha / "src" / "a.py"))
    talk.tool("Grep", pattern="status", path=str(alpha / "src"))

    reason = blocked(edit_hook.run(talk.payload(stop(alpha))))

    assert reason == (
        'HiveMind: you looked through the project (src/a.py, src) and nothing is recorded yet. '
        'Memory had nothing for "claim status code". If you learned something memory did not have '
        "(what something means, where it lives, why it works that way), record it now with add_note, "
        "or add_decision for a decision, so the next session finds it at once. If nothing new came "
        "up, just finish."
    )
    assert edit_hook.run(talk.payload(stop(alpha, active=True))) == ""
    talk.tool("Read", file_path=str(alpha / "src" / "b.py"))
    assert edit_hook.run(talk.payload(stop(alpha))) == ""  # not again straight away
    talk.tool("Glob", pattern="*.py")  # no path: the session's folder
    reason = blocked(edit_hook.run(talk.payload(stop(alpha))))  # EDIT_GAP replies later
    assert "you looked through the project (src/b.py, the project folder)" in reason


def test_a_record_after_looking_needs_no_reminder(alpha: Path, talk: Transcript) -> None:
    edit_hook.run(talk.payload(session_start(alpha)))
    talk.tool("Read", file_path=str(alpha / "src" / "a.py"))
    note.run("status 9 means the claim was reversed", root=alpha)

    assert edit_hook.run(talk.payload(stop(alpha))) == ""


def test_only_the_projects_own_files_since_the_session_began_count(alpha: Path, lobby: Path, talk: Transcript) -> None:
    talk.tool("Read", file_path=str(alpha / "src" / "a.py"))  # before: a resumed conversation
    edit_hook.run(talk.payload(session_start(alpha)))
    (lobby / "notes.txt").write_text("x", encoding="utf-8")
    talk.tool("Read", file_path=str(lobby / "notes.txt"))
    talk.tool("Read", file_path=str(alpha / ".hivemind" / "summary.md"))
    talk.search("cache key", found=True)
    talk.tool("Bash", command="python -m pytest -q")

    assert edit_hook.run(talk.payload(stop(alpha))) == ""


def test_shell_searches_and_a_missed_search_alone_count(alpha: Path, talk: Transcript) -> None:
    edit_hook.run(talk.payload(session_start(alpha)))
    talk.tool("Bash", command='grep -rn "status" src')
    assert "you looked through the project (shell searches)" in blocked(edit_hook.run(talk.payload(stop(alpha))))

    other = Transcript(talk.path.with_name("other.jsonl"), alpha)
    edit_hook.run(other.payload(session_start(alpha, session="s2")))
    other.search("claim status code")
    reason = blocked(edit_hook.run(other.payload(stop(alpha, session="s2"))))
    assert reason.startswith('HiveMind: you searched memory and nothing is recorded yet. Memory had nothing for "claim status code".')


def test_the_edit_reminder_names_a_missed_search(alpha: Path, talk: Transcript) -> None:
    edit_hook.run(talk.payload(session_start(alpha)))
    talk.search("retry limit")
    edit_hook.run(post_edit(alpha, alpha / "src" / "a.py"))

    reason = blocked(edit_hook.run(talk.payload(stop(alpha))))

    assert reason.startswith('HiveMind: you changed 1 file (src/a.py) and nothing is recorded yet. Memory had nothing for "retry limit". Before you finish')


def test_an_unreadable_or_odd_transcript_is_no_reminder(alpha: Path, talk: Transcript) -> None:
    edit_hook.run(talk.payload(session_start(alpha)))
    with talk.path.open("a", encoding="utf-8") as out:
        out.write('not json\n{"type": "assistant", "message": {"content": "text"}}\n[1, 2]\n')
        out.write(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read"}]}}))
    assert edit_hook.run(talk.payload(stop(alpha))) == ""  # the last line is still being written


def test_stop_respects_stop_hook_active(alpha: Path) -> None:
    edit_hook.run(session_start(alpha))
    edit_hook.run(post_edit(alpha, alpha / "src" / "a.py"))

    assert edit_hook.run(stop(alpha, active=True)) == ""

    edit_hook.run(post_edit(alpha, alpha / "src" / "b.py"))
    assert "you changed 2 files (src/a.py, src/b.py)" in blocked(edit_hook.run(stop(alpha)))


# ── PostToolUse on ExitPlanMode: an approved plan goes in plan.md ───────


def plan_mode(cwd: Path, session: str = "s1", response: object = None) -> dict[str, object]:
    return {**base("PostToolUse", cwd, session), "tool_name": "ExitPlanMode",
            "tool_input": {"plan": "1. Add the cache\n2. Test it"},
            "tool_response": response if response is not None else {"plan": "1. Add the cache"}}


def test_an_approved_plan_is_asked_into_plan_md(alpha: Path) -> None:
    out = json.loads(edit_hook.run(plan_mode(alpha)))

    assert out["hookSpecificOutput"]["hookEventName"] == "PostToolUse"
    assert out["hookSpecificOutput"]["additionalContext"] == hook_events.PLAN_APPROVED
    assert ".hivemind/plan.md" in hook_events.PLAN_APPROVED


def test_no_plan_prompt_outside_a_project_when_off_or_turned_down(alpha: Path, lobby: Path) -> None:
    assert edit_hook.run(plan_mode(lobby, session="s9")) == ""
    assert edit_hook.run(plan_mode(alpha, response={"is_error": True})) == ""
    hook_config.write_setting(hook_config.project_config(alpha), "plan_prompt", False)
    assert edit_hook.run(plan_mode(alpha)) == ""


def test_stop_is_quiet_when_memory_was_recorded(alpha: Path) -> None:
    edit_hook.run(session_start(alpha))
    edit_hook.run(post_edit(alpha, alpha / "src" / "a.py"))
    note.run("the cache key includes the locale", root=alpha)

    assert edit_hook.run(stop(alpha)) == ""


def test_only_records_since_the_last_check_count(alpha: Path) -> None:
    edit_hook.run(session_start(alpha))
    record(alpha, "recorded in the first turn")
    assert edit_hook.run(stop(alpha)) == ""  # turn 1: no edits

    edit_hook.run(post_edit(alpha, alpha / "src" / "a.py"))
    assert blocked(edit_hook.run(stop(alpha)))  # turn 2: edits, nothing new recorded


def test_events_git_captured_on_its_own_do_not_count(alpha: Path) -> None:
    edit_hook.run(session_start(alpha))
    edit_hook.run(post_edit(alpha, alpha / "src" / "a.py"))
    with (alpha / ".hivemind" / "events.jsonl").open("a", encoding="utf-8") as out:
        out.write(json.dumps({"type": "note", "summary": "commit: tweak", "auto_captured": True,
                              "capture_source": "git_post_commit"}) + "\n")

    assert blocked(edit_hook.run(stop(alpha)))


def test_stop_without_changes_or_without_a_project_is_quiet(alpha: Path, lobby: Path) -> None:
    edit_hook.run(session_start(alpha))
    assert edit_hook.run(stop(alpha)) == ""
    assert edit_hook.run(stop(lobby, session="s9")) == ""


def test_the_reason_names_three_files_then_counts(alpha: Path) -> None:
    for file in ("a.py", "b.py", "c.py", "d.py", "e.py"):
        edit_hook.run(post_edit(alpha, alpha / "src" / file))

    assert "you changed 5 files (src/a.py, src/b.py, src/c.py and 2 more)" in blocked(edit_hook.run(stop(alpha)))


def test_stop_reminder_off(alpha: Path) -> None:
    hook_config.write_setting(hook_config.project_config(alpha), "stop_reminder", False)
    edit_hook.run(post_edit(alpha, alpha / "src" / "a.py"))

    assert edit_hook.run(stop(alpha)) == ""


def test_conversations_do_not_share_activity(alpha: Path) -> None:
    edit_hook.run(post_edit(alpha, alpha / "src" / "a.py", session="s1"))

    assert edit_hook.run(stop(alpha, session="s2")) == ""
    assert blocked(edit_hook.run(stop(alpha, session="s1")))


# ── SessionEnd ──────────────────────────────────────────────────────────


def test_session_end_forgets_the_activity_and_writes_no_events(alpha: Path) -> None:
    edit_hook.run(session_start(alpha))
    edit_hook.run(post_edit(alpha, alpha / "src" / "a.py"))
    before = events_bytes(alpha)

    assert edit_hook.run(session_end(alpha)) == ""

    assert not hook_events.activity_path("s1").exists()
    assert not hook_events.files_path("s1").exists()
    assert events_bytes(alpha) == before
    assert edit_hook.run(stop(alpha)) == ""


# ── PreToolUse keeps working, and has its own switch ───────────────────


def test_edit_lessons_can_be_turned_off(alpha: Path) -> None:
    assert "ALPHA-SECRET bug" in context_of(edit_hook.run(pre_edit(alpha, alpha / "src" / "a.py")), "PreToolUse")

    hook_config.write_setting(hook_config.project_config(alpha), "edit_lessons", False)

    assert edit_hook.run(pre_edit(alpha, alpha / "src" / "a.py", session="s2")) == ""


# ── the installed command ───────────────────────────────────────────────


def test_the_hook_command_blocks_a_prompt_with_json(alpha: Path, beta: Path, lobby: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "hivemind.edit_hook"],
        input=json.dumps(prompt(lobby, "#bta")).encode(),
        capture_output=True, timeout=60,
        env={**os.environ, "PYTHONPATH": str(Path(edit_hook.__file__).parents[1])},
    )

    assert result.returncode == 0
    assert result.stderr == b""
    assert json.loads(result.stdout) == {"decision": "block", "reason": "No project named bta. Did you mean #beta?"}
