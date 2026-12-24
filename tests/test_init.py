from __future__ import annotations

from typer.testing import CliRunner

from hivemind.cli import app


def test_init_creates_hivemind_files(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()

    result = runner.invoke(app, ["init"], catch_exceptions=False)

    assert result.exit_code == 0
    assert (tmp_path / ".hivemind").is_dir()
    assert (tmp_path / ".hivemind" / "summary.md").is_file()
    assert (tmp_path / ".hivemind" / "AI_INSTRUCTIONS.md").is_file()
    assert (tmp_path / ".hivemind" / "purpose.md").is_file()
    assert not (tmp_path / ".hivemind" / "PROJECT_MAP.md").exists()
    assert (tmp_path / ".hivemind" / "events.jsonl").is_file()
    assert (tmp_path / ".hivemind" / "issues").is_dir()
    assert (tmp_path / ".hivemind" / "config.toml").is_file()
    # HiveMind: memory stays local; the repo's own .gitignore is not written.
    assert (tmp_path / ".hivemind" / ".gitignore").read_text(encoding="utf-8").strip().endswith("*")
    assert not (tmp_path / ".gitignore").exists()

    summary = (tmp_path / ".hivemind" / "summary.md").read_text(encoding="utf-8")
    instructions = (tmp_path / ".hivemind" / "AI_INSTRUCTIONS.md").read_text(
        encoding="utf-8"
    )
    purpose = (tmp_path / ".hivemind" / "purpose.md").read_text(encoding="utf-8")
    assert "Project purpose" in summary
    # Setup is the checklist start_session shows, not prose in the summary.
    assert "Setup Mode" not in summary
    assert "HiveMind rules" in instructions
    assert "purpose.md" in instructions
    # L-036: the rules name both the MCP tools and the `hm` commands, for
    # clients with and without MCP.
    assert "hm attempt" in instructions
    assert "record_attempt" in instructions
    assert purpose == f"# Purpose — {tmp_path.name}\n\nNot described yet.\n"


def test_instructions_command_prints_ai_protocol(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()

    runner.invoke(app, ["init"], catch_exceptions=False)
    result = runner.invoke(app, ["instructions"], catch_exceptions=False)

    assert result.exit_code == 0
    assert "HiveMind rules" in result.stdout
    # L-036: both the MCP tool (`record_fix`) and the command (`hm fix`).
    assert "hm fix" in result.stdout
    assert "record_fix" in result.stdout


def test_map_command_prints_the_code_map(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "app.py").write_text("def main():\n    return 1\n", encoding="utf-8")
    runner = CliRunner()

    runner.invoke(app, ["init"], catch_exceptions=False)
    result = runner.invoke(app, ["map"], catch_exceptions=False)

    assert result.exit_code == 0
    assert result.stdout.startswith(f"Code map of {tmp_path.name}:")
    assert "app.py" in result.stdout
    assert not (tmp_path / ".hivemind" / "PROJECT_MAP.md").exists()
