"""The code map (code_map.py): what a project's code defines, imports and
uses, kept current, and asked through the MCP tools, `hm map` and the hooks."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from hivemind import code_map
from hivemind.storage import initialize


def write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def touch_later(path: Path) -> None:
    """A new mtime even on file systems with coarse timestamps."""
    stamp = path.stat().st_mtime + 5
    os.utime(path, (stamp, stamp))


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A src-layout package, its tests, a script folder and some JS."""
    root = tmp_path / "proj"
    root.mkdir()
    initialize(root)
    write(root, "src/shop/__init__.py", '"""The shop."""\nfrom shop.orders import Order\n')
    write(root, "src/shop/store.py", (
        '"""Where orders are kept."""\n'
        "import json\n"
        "LIMIT = 10\n"
        "\n"
        "class Store:\n"
        "    def save(self, order):\n"
        '        """Write one order."""\n'
        "        return self._encode(order)\n"
        "\n"
        "    def _encode(self, order):\n"
        "        return json.dumps(order)\n"
        "\n"
        "def open_store(path: str) -> Store:\n"
        "    return Store()\n"
    ))
    write(root, "src/shop/orders.py", (
        "from .store import Store, open_store, LIMIT\n"
        "from shop import store as store_module\n"
        "\n"
        "class Order(Store):\n"
        "    def place(self):\n"
        "        self.save(self)\n"
        "        return store_module.open_store('x')\n"
        "\n"
        "def checkout(items, open_store=None):\n"
        "    # the parameter shadows the import: not a use\n"
        "    return open_store\n"
        "\n"
        "def total(items):\n"
        "    def add(a, b):\n"
        "        return a + b\n"
        "    return add(len(items), LIMIT)\n"
    ))
    write(root, "src/shop/api.py", (
        "import shop.orders\n"
        "from shop import Order\n"
        "\n"
        "def handle(cart):\n"
        "    order = Order()\n"
        "    order.place()\n"
        "    cart.place()\n"
        "    return shop.orders.total(cart)\n"
    ))
    write(root, "tests/test_orders.py", (
        "from shop.orders import total\n"
        "\n"
        "def test_total():\n"
        "    assert total([1]) == 11\n"
    ))
    write(root, "web/util.js", "function E(s){return String(s);}\nexport const LIMIT = 3;\n")
    write(root, "web/page.js", (
        "import { E } from './util';\n"
        "var UI = {};\n"
        "UI.show = function(x) {\n"
        "  return E(x);\n"
        "};\n"
        "const draw = (y) => {\n"
        "  // E(comment) is not a use\n"
        "  return UI.show(y) + 'E(string)';\n"
        "};\n"
        "class Panel {\n"
        "  open(a) {\n"
        "    return draw(a);\n"
        "  }\n"
        "}\n"
    ))
    write(root, "README.md", "# Shop\n")
    # never listed
    write(root, "node_modules/lib/index.js", "function hidden(){}\n")
    write(root, "venv/lib/x.py", "def hidden(): pass\n")
    write(root, ".git/config.py", "x = 1\n")
    write(root, "src/shop/__pycache__/store.cpython-313.py", "x = 1\n")
    return root


def ids(cm: code_map.CodeMap, name: str) -> list[str]:
    return cm.find(name)


def users(cm: code_map.CodeMap, ident: str) -> set[tuple[str, str]]:
    return {(r[0], r[1]) for r in cm.used_by.get(ident, [])}


# ── reading the files ───────────────────────────────────────────────────


def test_the_walk_lists_the_projects_files_and_skips_noise(project: Path) -> None:
    files = set(code_map.scan(project))
    assert {"src/shop/store.py", "src/shop/api.py", "tests/test_orders.py",
            "web/page.js", "README.md"} <= files
    assert not any(part in f for f in files for part in ("node_modules", "venv/", ".git", "__pycache__", ".hivemind"))


def test_python_definitions_come_with_lines_signatures_and_docs(project: Path) -> None:
    entry = code_map.read_file(project, "src/shop/store.py")
    defs = {d["name"]: d for d in entry["defs"]}
    assert entry["doc"] == "Where orders are kept."
    assert defs["LIMIT"]["kind"] == "variable"
    assert defs["Store"]["kind"] == "class" and defs["Store"]["line"] == 5
    assert defs["Store.save"] == {"name": "Store.save", "kind": "method", "line": 6, "end": 8,
                                  "doc": "Write one order.", "sig": "(self, order)"}
    assert defs["open_store"]["sig"] == "(path: str) -> Store"


def test_a_file_that_does_not_parse_is_listed_not_fatal(project: Path) -> None:
    write(project, "src/shop/broken.py", "def oops(:\n")
    cm = code_map.CodeMap(code_map.build(project))
    assert cm.files["src/shop/broken.py"]["error"] == "could not parse"


# ── resolving across the project ────────────────────────────────────────


def test_imports_resolve_in_a_src_layout(project: Path) -> None:
    cm = code_map.CodeMap(code_map.build(project))
    edges = set(map(tuple, ((s, t) for s, t, _ in cm.data["imports"])))
    assert ("src/shop/orders.py", "src/shop/store.py") in edges        # relative
    assert ("src/shop/api.py", "src/shop/orders.py") in edges          # import shop.orders
    assert ("src/shop/api.py", "src/shop/orders.py") in edges          # re-exported by __init__
    assert ("tests/test_orders.py", "src/shop/orders.py") in edges     # tests import the package
    assert ("web/page.js", "web/util.js") in edges                     # relative JS import
    assert not any(t in ("json", "os") for _, t in edges)


def test_references_resolve_to_the_definition_they_name(project: Path) -> None:
    cm = code_map.CodeMap(code_map.build(project))
    store_save = "src/shop/store.py::Store.save"
    # self.save() in a subclass, through the base class in another module
    assert ("src/shop/orders.py", "Order.place") in users(cm, store_save)
    # self._encode() in the same class
    assert ("src/shop/store.py", "Store.save") in users(cm, "src/shop/store.py::Store._encode")
    # a module alias, an attribute chain, and a re-export through __init__
    assert ("src/shop/orders.py", "Order.place") in users(cm, "src/shop/store.py::open_store")
    assert ("src/shop/api.py", "handle") in users(cm, "src/shop/orders.py::total")
    assert ("src/shop/api.py", "handle") in users(cm, "src/shop/orders.py::Order")
    assert ("tests/test_orders.py", "test_total") in users(cm, "src/shop/orders.py::total")
    # a nested function, and a module constant through an import
    assert ("src/shop/orders.py", "total") in users(cm, "src/shop/orders.py::total.add")
    assert ("src/shop/orders.py", "total") in users(cm, "src/shop/store.py::LIMIT")
    # a parameter that shadows an imported name is not a use of it
    assert ("src/shop/orders.py", "checkout") not in users(cm, "src/shop/store.py::open_store")


def test_a_local_of_a_known_class_resolves_its_methods(project: Path) -> None:
    write(project, "src/shop/typed.py", (
        "from shop.store import Store\n"
        "import shop.orders as orders\n"
        "\n"
        "def keep(store: Store | None, other: 'Store', order: orders.Order):\n"
        "    store.save(1)\n"
        "    other.save(2)\n"
        "    order.place()\n"
        "    fresh: Store = make()\n"
        "    fresh.save(3)\n"
        "    twice = Store()\n"
        "    twice = 5\n"
        "    twice.save(4)\n"
    ))
    cm = code_map.CodeMap(code_map.build(project))
    save_lines = {r[3] for r in cm.used_by["src/shop/store.py::Store.save"] if r[0] == "src/shop/typed.py"}
    assert save_lines == {5, 6, 9}  # `twice` is set to two things: not known
    assert ("src/shop/typed.py", "keep") in users(cm, "src/shop/orders.py::Order.place")
    # order = Order(); order.place() in api.py
    assert ("src/shop/api.py", "handle") in users(cm, "src/shop/orders.py::Order.place")


def test_a_call_on_an_unknown_object_is_only_possibly_a_use(project: Path) -> None:
    cm = code_map.CodeMap(code_map.build(project))
    place = {r[3] for r in cm.used_by["src/shop/orders.py::Order.place"] if r[0] == "src/shop/api.py"}
    assert place == {6}  # order.place(); cart.place() is not known
    assert ("src/shop/api.py", "handle", 7) in cm.possible_calls("place")
    report = code_map.users_report(cm, "Order.place")
    assert "possibly" in report and "src/shop/api.py handle L7" in report


def test_javascript_is_read_by_pattern(project: Path) -> None:
    cm = code_map.CodeMap(code_map.build(project))
    names = {d["name"]: d["kind"] for d in cm.files["web/page.js"]["defs"]}
    assert names == {"UI": "variable", "UI.show": "method", "draw": "function",
                     "Panel": "class", "Panel.open": "method"}
    e_users = cm.used_by["web/util.js::E"]
    assert {(r[0], r[1]) for r in e_users} == {("web/page.js", "UI.show")}  # not the comment or the string
    assert all(r[4] == "~" for r in e_users)  # matched by name
    assert ("web/page.js", "Panel.open") in users(cm, "web/page.js::draw")


# ── keeping it current ──────────────────────────────────────────────────


def test_refresh_follows_changes_new_files_and_deletions(project: Path) -> None:
    code_map.write(project)
    data, changed = code_map.refresh(project)
    assert not changed

    api = write(project, "src/shop/api.py", "from shop.store import open_store\n\ndef serve():\n    return open_store('y')\n")
    touch_later(api)
    write(project, "src/shop/extra.py", "def helper():\n    return 1\n")
    (project / "web" / "page.js").unlink()
    data, changed = code_map.refresh(project)

    assert changed
    cm = code_map.CodeMap(data)
    assert "web/page.js" not in cm.files
    assert cm.find("helper") == ["src/shop/extra.py::helper"]
    assert ("src/shop/api.py", "serve") in users(cm, "src/shop/store.py::open_store")
    assert not cm.find("handle")
    assert code_map.load(project)["files"].keys() == cm.files.keys()  # written


def test_update_rereads_only_the_edited_files(project: Path) -> None:
    assert code_map.update(project, ["src/shop/api.py"]) is False  # no map yet: left alone
    code_map.write(project)
    write(project, "src/shop/api.py", "def renamed():\n    return 1\n")
    write(project, "src/shop/store.py", "def unseen():\n    return 2\n")  # changed outside the edit

    assert code_map.update(project, [str(project / "src" / "shop" / "api.py"), "/elsewhere/x.py",
                                     str(project / ".hivemind" / "plan.md")])

    data = code_map.load(project)
    assert [d["name"] for d in data["files"]["src/shop/api.py"]["defs"]] == ["renamed"]
    assert "unseen" not in {d["name"] for d in data["files"]["src/shop/store.py"]["defs"]}
    # the next read catches the other change
    cm = code_map.CodeMap(code_map.refresh(project)[0])
    assert cm.find("unseen") == ["src/shop/store.py::unseen"]


def test_current_rescans_at_most_every_few_seconds(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    first = code_map.current(project)
    assert code_map.current(project) is first
    monkeypatch.setattr(code_map, "RESCAN_SECONDS", 0.0)
    assert code_map.current(project) is first  # nothing changed: same map
    write(project, "src/shop/new.py", "def fresh():\n    pass\n")
    assert code_map.current(project).find("fresh")


def test_the_map_is_a_derived_gitignored_file_and_never_memory(project: Path, tmp_path: Path) -> None:
    events = (project / ".hivemind" / "events.jsonl").read_bytes()
    out, data = code_map.write(project)
    assert out == project / ".hivemind" / "code_map.json"
    assert json.loads(out.read_text(encoding="utf-8"))["version"] == code_map.VERSION
    assert (project / ".hivemind" / "events.jsonl").read_bytes() == events
    shared = tmp_path / "shared"
    shared.mkdir()
    initialize(shared, share=True)
    assert ".hivemind/code_map.json" in (shared / ".gitignore").read_text(encoding="utf-8")


def test_a_map_from_another_version_is_built_again(project: Path) -> None:
    path = code_map.map_path(project)
    path.write_text(json.dumps({"version": 0, "files": {}}), encoding="utf-8")
    assert code_map.load(project) is None
    assert code_map.current(project).find("open_store")


# ── answers ─────────────────────────────────────────────────────────────


def test_answers_overview_folder_and_outline(project: Path) -> None:
    overview = code_map.answer(project)
    assert overview.startswith("Code map of proj:")
    assert "src/shop/" in overview and "Most imported" in overview and "find_symbol" in overview

    folder = code_map.answer(project, "src/shop")
    assert "store.py (python" in folder and "Where orders are kept." in folder

    outline = code_map.answer(project, "store.py")  # a unique file name is enough
    assert outline.startswith("src/shop/store.py - python")
    assert "L6 method Store.save(self, order) - Write one order." in outline
    assert "Also imports (outside the project): json" in outline
    assert "Imported by" in outline and "src/shop/orders.py" in outline

    assert "No file or folder" in code_map.answer(project, "nowhere/at_all.py")


def test_find_symbol_and_who_uses(project: Path) -> None:
    cm = code_map.current(project)
    found = code_map.symbol_report(cm, "open_store")
    assert found.startswith("src/shop/store.py:13-14 function open_store(path: str) -> Store")
    # Order.place's call; checkout's parameter only shadows the name
    assert "used 1 time in 1 file: src/shop/orders.py (1)" in found
    assert "Did you" not in code_map.symbol_report(cm, "Store.save")
    assert "closest" in code_map.symbol_report(cm, "open_stor")

    deep = code_map.users_report(cm, "Store._encode", depth=3)
    assert "Directly" in deep and "src/shop/store.py: Store.save" in deep
    assert "2 steps away" in deep and "src/shop/orders.py: Order.place" in deep
    assert "3 steps away" in deep and "src/shop/api.py: handle" in deep

    # a full id, as find_symbol prints it, names that one definition
    by_id = code_map.users_report(cm, "src/shop/store.py::Store._encode", depth=2)
    assert "Nothing named" not in by_id and "src/shop/orders.py: Order.place" in by_id
    assert "Nothing named" not in code_map.users_report(cm, "src/shop/store.py::open_store")

    by_file = code_map.users_report(cm, "src/shop/store.py")
    assert "imported by" in by_file and "open_store" in by_file
    assert "Tests that reach it" in code_map.users_report(cm, "total")
    assert "Nothing named" in code_map.users_report(cm, "no_such_thing")


def test_outputs_are_plain_ascii_for_a_windows_console(project: Path) -> None:
    cm = code_map.current(project)
    for text in (code_map.answer(project), code_map.answer(project, "src/shop/orders.py"),
                 code_map.symbol_report(cm, "Store"), code_map.users_report(cm, "Store.save", 3)):
        text.encode("cp1252")


# ── the MCP tools and the search hint ───────────────────────────────────


@pytest.fixture
def served(project: Path, monkeypatch: pytest.MonkeyPatch):
    from hivemind import mcp_server

    monkeypatch.setattr(mcp_server, "_PROJECT_ROOT", project)
    return mcp_server


def test_the_tools_answer_from_the_map(served) -> None:
    assert served.get_project_map().startswith("Code map of proj:")
    assert "Store.save" in served.get_project_map("src/shop/store.py")
    assert "open_store" in served.find_symbol("open_store")
    assert "src/shop/orders.py: Order.place" in served.who_uses("Store.save", depth=2)


def test_the_search_hint_points_at_the_map_until_it_is_asked(served) -> None:
    def hint(**kw) -> str:
        reply = json.loads(served.code_search_hint(**kw))
        return reply.get("hookSpecificOutput", {}).get("additionalContext", "")

    first = hint(kind="grep", pattern=r"def\s+open_store", path="${tool_input.path}")
    assert 'find_symbol("open_store")' in first and "code map" in first
    later = hint(kind="shell", command='rg -n "Store.save" src')
    assert later.startswith("HiveMind: ") and len(later) < len(first)
    assert 'get_project_map("src/shop")' in hint(kind="glob", pattern="src/shop/**/*.py")

    served.find_symbol("Store")
    assert served.code_search_hint(kind="grep", pattern="Store") == "{}"


def test_the_search_hint_stays_quiet_without_a_project_or_when_off(served, project: Path, monkeypatch) -> None:
    from hivemind import hook_config

    monkeypatch.setattr(hook_config, "enabled", lambda name, root: name != "code_map")
    assert served.code_search_hint(kind="grep", pattern="x") == "{}"
    monkeypatch.setattr(served, "_PROJECT_ROOT", None)
    monkeypatch.chdir(project.parent)
    assert served.code_search_hint(kind="grep", pattern="x") == "{}"


def test_the_search_hint_never_fails_a_search(served, monkeypatch) -> None:
    def broken(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(served, "_search_hint", broken)
    assert served.code_search_hint(kind="grep", pattern="x") == "{}"


@pytest.mark.parametrize(("command", "pattern"), [
    # #0026: no part of these searches; the quoted folder is a cd's.
    ('cd "C:/Users/me/Documents/Project Hivemind/dev" && python -m pytest -q', None),
    (('cd "/c/Users/me/Documents/x/dev" && PY=python; for v in .venv venv; do '
      '[ -x "$v/Scripts/python.exe" ] && PY="$v/Scripts/python.exe" && break; done; '
      '"$PY" -m pytest -q 2>&1 | tail -40'), None),
    ("ls tests | head -50; cat pyproject.toml", None),
    # The pattern is the search's own, wherever it stands.
    (r'cd "C:/x/Documents" && rg -n "def\s+open_store" src', r"def\s+open_store"),
    ("grep -rn --include=*.py Store src/", "Store"),
    ('rg -t py -g "*.py" -A 3 Store', "Store"),
    ("rg -e open_store src", "open_store"),
    ("grep -rn 'Order|Store' src", "Order|Store"),
    ('git grep -n "class Order" -- src', "class Order"),
    ('find . -name "*.py" | xargs grep -l Store', "Store"),
    ("cd dev\nrg Store.save", "Store.save"),
    ('Get-ChildItem -Recurse | Select-String -Pattern "Store.save"', "Store.save"),
    (r'sls "open_store" -Path src\*.py', "open_store"),
    ("rg --files", ""),
])
def test_a_shell_search_is_known_by_its_own_pattern(served, command, pattern) -> None:
    assert served._shell_search_pattern(command) == pattern


def test_a_shell_command_that_searches_nothing_gets_no_hint(served) -> None:
    def hint(**kw) -> str:
        reply = json.loads(served.code_search_hint(**kw))
        return reply.get("hookSpecificOutput", {}).get("additionalContext", "")

    assert hint(kind="shell", command='cd "C:/Users/me/Documents/proj" && python -m pytest') == ""
    first = hint(kind="shell", command='cd "C:/Users/me/Documents/proj" && rg -n "open_store" src')
    assert 'find_symbol("open_store")' in first and "code map" in first
    assert "Documents" not in first


def test_one_search_asked_by_several_hooks_gets_one_hint(served) -> None:
    # Claude Code runs every `if` hook for a command it cannot take apart.
    asked = {"kind": "shell", "command": 'for f in a b; do rg -n "Store" "$f"; done'}
    replies = [served.code_search_hint(**asked) for _ in range(4)]
    assert replies[0] != "{}" and replies[1:] == ["{}"] * 3
    assert served.code_search_hint(kind="grep", pattern="Order") != "{}"


# ── hooks and the brief ─────────────────────────────────────────────────


def test_an_edit_updates_the_map(project: Path) -> None:
    from hivemind import edit_hook

    code_map.write(project)
    path = write(project, "src/shop/api.py", "def after_edit():\n    return 1\n")
    payload = {"session_id": "s1", "transcript_path": "/t/x.jsonl", "cwd": str(project),
               "hook_event_name": "PostToolUse", "tool_name": "Write",
               "tool_input": {"file_path": str(path), "content": "x"}, "tool_response": {"success": True}}
    assert edit_hook.run(payload) == ""
    data = code_map.load(project)
    assert [d["name"] for d in data["files"]["src/shop/api.py"]["defs"]] == ["after_edit"]


def test_the_brief_says_what_the_map_holds_without_building_it(project: Path) -> None:
    from hivemind import session_brief

    before = session_brief.build_brief(project, "proj")
    assert "## Code map" in before and "built on the first question" in before
    assert not code_map.map_path(project).exists()
    code_map.write(project)
    after = session_brief.build_brief(project, "proj")
    assert "definitions" in after and "find_symbol(name)" in after


def test_hm_map_prints_the_same_answers(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from hivemind.cli import app

    monkeypatch.chdir(project / "src")  # from a subfolder too
    runner = CliRunner()
    assert runner.invoke(app, ["map"]).output.startswith("Code map of proj:")
    assert "Store.save" in runner.invoke(app, ["map", "src/shop/store.py"]).output
    assert "open_store" in runner.invoke(app, ["map", "--find", "open_store"]).output
    assert "2 steps away" in runner.invoke(app, ["map", "--uses", "Store._encode", "--depth", "2"]).output
    built = runner.invoke(app, ["map", "--build"]).output
    assert built.startswith("Built ") and "definitions" in built


def test_a_big_tree_is_cut_not_hung(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(code_map, "MAX_FILES", 5)
    for i in range(20):
        write(tmp_path, f"pkg/m{i:02}.py", "x = 1\n")
    start = time.perf_counter()
    assert len(code_map.scan(tmp_path)) == 5
    assert time.perf_counter() - start < 5
