"""The project's purpose, `.hivemind/purpose.md`: the `purpose` seeder, and the
move out of the project map earlier versions kept.

`hm init` fills purpose.md from what the repo already says, in this order:
the README's opening paragraphs (badges, HTML, code and headings are skipped,
and so are sections such as Installation or License); the description in
pyproject.toml, package.json or setup.cfg; an overview page in docs/; the
repo's own CLAUDE.md or AGENTS.md, without HiveMind's blocks. With none of
those it describes the folders, main scripts and languages.

It writes only while the purpose is missing, empty or the placeholder; a
purpose someone wrote is never replaced, and plan.md is never touched. The
text ends with a "Seeded by hm init" line, so the first AI session checks it,
corrects it and deletes the line. Nothing here reads outside the project
folder.

Earlier versions kept the purpose under `## Project purpose` in a
hand-written `.hivemind/PROJECT_MAP.md`. The code map replaced that file;
`migrate_map` (run by self_refresh at each session start, by `hm setup` and
by `hm init`) copies the purpose into purpose.md and deletes the old map.
"""
from __future__ import annotations

import configparser
import json
import os
import re
from collections import Counter
from pathlib import Path

from hivemind.storage import (
    MEM_DIR,
    PROJECT_MAP_FILE,
    PURPOSE_FILE,
    initial_purpose,
    purpose_heading,
)

SEED_MARK = "_Seeded by hm init from "
_SEED_LINE = re.compile(r"^_Seeded by hm init from (?P<source>.+?): .*$", re.MULTILINE)
_SECTION = re.compile(r"^## Project purpose[ \t]*\n(?P<body>.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL)
# The code-structure cache earlier versions wrote; the code map replaced it.
OLD_STRUCTURE_FILE = "structure.json"

MAX_CHARS = 600
MIN_CHARS = 20
MIN_WORDS = 4

README_NAMES = ("README.md", "README.rst", "README.txt", "README", "readme.md", "Readme.md")
DOC_PAGES = (
    "docs/overview.md", "docs/index.md", "docs/README.md", "docs/about.md",
    "docs/introduction.md", "docs/intro.md", "doc/overview.md", "doc/index.md", "doc/README.md",
)
AGENT_FILES = ("CLAUDE.md", "AGENTS.md")

_SKIP_SECTION = re.compile(
    r"\b(install\w*|set ?up|getting started|quick ?start|usage|how to (use|run)|requirements|"
    r"prerequisites|licen[cs]e|contribut\w*|change ?log|table of contents|contents|toc|build\w*|"
    r"test\w*|development|deploy\w*|faq|support|authors?|acknowledg\w*|badges?|roadmap|"
    r"commands?|configuration|troubleshoot\w*)\b",
    re.IGNORECASE,
)
_PREFER_SECTION = re.compile(
    r"\b(overview|about|purpose|introduction|intro|description|summary|what (it|this \w+) (is|does))\b",
    re.IGNORECASE,
)
_BOILERPLATE = re.compile(
    r"(provides guidance to|guidance for (claude|codex|ai)|when working with code in this repository|"
    r"instructions for (ai|claude|codex|agents))",
    re.IGNORECASE,
)

LANGUAGES = {
    ".py": "Python", ".ipynb": "Jupyter notebooks", ".js": "JavaScript", ".jsx": "JavaScript",
    ".mjs": "JavaScript", ".cjs": "JavaScript", ".ts": "TypeScript", ".tsx": "TypeScript",
    ".java": "Java", ".kt": "Kotlin", ".scala": "Scala", ".go": "Go", ".rs": "Rust",
    ".cs": "C#", ".cpp": "C++", ".cc": "C++", ".hpp": "C++", ".c": "C", ".rb": "Ruby",
    ".php": "PHP", ".r": "R", ".rmd": "R Markdown", ".sql": "SQL", ".sas": "SAS",
    ".swift": "Swift", ".ps1": "PowerShell", ".sh": "shell scripts", ".dart": "Dart", ".jl": "Julia",
    ".lua": "Lua", ".tf": "Terraform", ".vue": "Vue", ".html": "HTML", ".css": "CSS",
}
_ENTRY_STEMS = ("main", "app", "run", "manage", "cli", "server", "index", "start", "pipeline")
_WALK_DEPTH = 4
_WALK_FILES = 5000


# ── reading prose out of a document ─────────────────────────────────────


def _paragraphs(text: str) -> list[tuple[int, int, str, str]]:
    """(section number, heading level, heading, paragraph) per paragraph.

    Section 0 is the text before any heading. A title is a level-1 heading:
    `# Title`, or a line underlined with `=` (and, in reStructuredText, the
    first underline style used). Works for Markdown and reStructuredText.
    """
    text = re.sub(r"<!--.*?-->", "", text.replace("\r\n", "\n"), flags=re.DOTALL)
    text = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.DOTALL)  # front matter
    lines = text.split("\n")
    found: list[tuple[int, int, str, str]] = []
    section, level, heading = 0, 0, ""
    block: list[str] = []
    styles: list[str] = []
    fence = None

    def flush() -> None:
        if block:
            found.append((section, level, heading, " ".join(block)))
            block.clear()

    index = 0
    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if fence:
            if stripped.startswith(fence):
                fence = None
            index += 1
            continue
        if stripped.startswith(("```", "~~~")):
            flush()
            fence = stripped[:3]
            index += 1
            continue
        atx = re.match(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$", line)
        below = lines[index + 1].strip() if index + 1 < len(lines) else ""
        underline = re.fullmatch(r"([=\-~^*#])\1{2,}", below)
        if atx or (stripped and underline and not block):
            flush()
            section += 1
            if atx:
                level, heading = len(atx.group(1)), atx.group(2)
                index += 1
            else:
                style = underline.group(1)
                if style not in styles:
                    styles.append(style)
                level = 1 if style == "=" or styles.index(style) == 0 else 2
                heading = stripped
                index += 2
            continue
        if not stripped or re.fullmatch(r"([=\-~^*#_])\1{2,}", stripped):
            flush()
            index += 1
            continue
        block.append(stripped)
        index += 1
    flush()
    return found


def _clean(paragraph: str) -> str:
    """Prose without images, link targets, HTML tags or quote marks."""
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", paragraph)
    text = re.sub(r"\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\[[^\]]*\]", r"\1", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"(^|\s)>\s?", r"\1", text)
    return " ".join(text.split())


def _is_prose(paragraph: str) -> bool:
    raw = paragraph.lstrip()
    if raw.startswith(("<", "|", "- ", "* ", "+ ", ".. ", "[!", "![", "$ ", ">>> ")):
        return False
    if re.match(r"^\d+[.)]\s", raw) or re.fullmatch(r"(\|[^|]+\|\s*)+", raw):
        return False
    text = _clean(paragraph)
    return len(text) >= MIN_CHARS and len(text.split()) >= MIN_WORDS and not _BOILERPLATE.search(text)


def _join(paragraphs: list[str]) -> str:
    """Up to two paragraphs, cut at a sentence end within MAX_CHARS."""
    text = paragraphs[0]
    if len(paragraphs) > 1 and len(text) < MAX_CHARS // 2:
        text = f"{text}\n\n{paragraphs[1]}"
    if len(text) <= MAX_CHARS:
        return text
    cut = text[:MAX_CHARS]
    end = max(cut.rfind(". "), cut.rfind(".\n"))
    return cut[: end + 1] if end > MAX_CHARS // 3 else cut.rsplit(" ", 1)[0] + "…"


def describe(text: str) -> str | None:
    """The opening description in a README-like document, or None.

    The intro (before any heading, or under the title) comes first; then a
    section such as Overview or About; then any section that is not about
    installing, using, testing or licensing.
    """
    sections: dict[int, tuple[int, str, list[str]]] = {}
    for number, level, heading, paragraph in _paragraphs(text):
        if _is_prose(paragraph):
            sections.setdefault(number, (level, heading, []))[2].append(_clean(paragraph))
    if not sections:
        return None
    first = min(sections)
    if first == 0 or (first == 1 and sections[1][0] == 1):
        return _join(sections[first][2])
    for wanted in (_PREFER_SECTION, None):
        for number in sorted(sections):
            _, heading, paragraphs = sections[number]
            if _SKIP_SECTION.search(heading):
                continue
            if wanted is None or wanted.search(heading):
                return _join(paragraphs)
    return None


# ── the sources, in order ───────────────────────────────────────────────


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8-sig", errors="replace") if path.is_file() else None
    except OSError:
        return None


def _from_readme(root: Path) -> tuple[str, str] | None:
    for name in README_NAMES:
        text = _read(root / name)
        if text:
            found = describe(text)
            if found:
                return found, name
    return None


def _usable(description: object) -> str | None:
    if not isinstance(description, str):
        return None
    text = " ".join(description.split())
    return text if len(text) >= 10 and len(text.split()) >= 2 else None


def _pyproject_description(root: Path) -> str | None:
    text = _read(root / "pyproject.toml")
    if not text:
        return None
    try:
        import tomllib

        data = tomllib.loads(text)
        tool = data.get("tool") or {}
        return _usable((data.get("project") or {}).get("description")) or _usable(
            (tool.get("poetry") or {}).get("description") if isinstance(tool, dict) else None
        )
    except Exception:  # noqa: BLE001 - Python 3.10, or a file that does not parse
        match = re.search(r'^\s*description\s*=\s*["\'](.+?)["\']\s*$', text, re.MULTILINE)
        return _usable(match.group(1)) if match else None


def _package_json_description(root: Path) -> str | None:
    text = _read(root / "package.json")
    try:
        data = json.loads(text) if text else None
    except ValueError:
        return None
    return _usable(data.get("description")) if isinstance(data, dict) else None


def _setup_cfg_description(root: Path) -> str | None:
    text = _read(root / "setup.cfg")
    if not text:
        return None
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(text)
        value = parser.get("metadata", "description", fallback=None)
    except configparser.Error:
        return None
    if value and value.strip().startswith(("file:", "attr:")):
        return None
    return _usable(value)


def manifest_description(root: Path) -> tuple[str, str] | None:
    for reader, name in (
        (_pyproject_description, "pyproject.toml"),
        (_package_json_description, "package.json"),
        (_setup_cfg_description, "setup.cfg"),
    ):
        found = reader(root)
        if found:
            return found, name
    return None


def _from_docs(root: Path) -> tuple[str, str] | None:
    for relative in DOC_PAGES:
        text = _read(root / relative)
        found = describe(text) if text else None
        if found:
            return found, relative
    return None


def _from_agent_docs(root: Path) -> tuple[str, str] | None:
    from hivemind.cold_start import BRIDGE_MARKERS, strip_blocks
    from hivemind.commands.export import MEMORY_MARKERS
    from hivemind.commands.wrap import CONTEXT_MARKERS

    for name in AGENT_FILES:
        text = _read(root / name)
        if not text:
            continue
        found = describe(strip_blocks(text, (*BRIDGE_MARKERS, *MEMORY_MARKERS, *CONTEXT_MARKERS)))
        if found:
            return found, name
    return None


def _walk(root: Path):
    from hivemind.commands.init import _IGNORE_FOLDERS

    base = len(root.parts)
    seen = 0
    for current, folders, files in os.walk(root):
        here = Path(current)
        folders[:] = sorted(
            name for name in folders if not name.startswith(".") and name not in _IGNORE_FOLDERS
        )
        if len(here.parts) - base >= _WALK_DEPTH:
            folders[:] = []
        for name in files:
            seen += 1
            if seen > _WALK_FILES:
                return
            yield here, name


def _generic(root: Path) -> tuple[str, str] | None:
    from hivemind.commands.init import _detect_main_folders

    counts: Counter = Counter()
    for _, name in _walk(root):
        language = LANGUAGES.get(Path(name).suffix.lower())
        if language:
            counts[language] += 1
    folders = [name for name, _ in _detect_main_folders(root)][:8]
    top = []
    try:
        top = sorted(
            path.name for path in root.iterdir()
            if path.is_file() and path.suffix.lower() in LANGUAGES and path.suffix.lower() not in (".html", ".css")
        )
    except OSError:
        pass
    scripts = sorted(top, key=lambda name: (Path(name).stem.lower() not in _ENTRY_STEMS, name))[:4]
    if not counts and not folders and not scripts:
        return None
    languages = [name for name, _ in counts.most_common(3)]
    if languages:
        named = languages[0] if len(languages) == 1 else ", ".join(languages[:-1]) + " and " + languages[-1]
        sentences = [f"A project written mostly in {named}."]
    else:
        sentences = ["A project folder."]
    if folders:
        sentences.append("Main folders: " + ", ".join(f"`{name}/`" for name in folders) + ".")
    if scripts:
        sentences.append("Main scripts: " + ", ".join(f"`{name}`" for name in scripts) + ".")
    return " ".join(sentences), "the folder layout"


def find_purpose(root: Path) -> tuple[str, str] | None:
    """(description, where it came from), from the first source that has one."""
    for source in (_from_readme, manifest_description, _from_docs, _from_agent_docs, _generic):
        try:
            found = source(root)
        except Exception:  # noqa: BLE001 - one unreadable file never stops init
            found = None
        if found:
            return found
    return None


# ── purpose.md ──────────────────────────────────────────────────────────


def body(text: str) -> str:
    """The purpose in purpose.md's text: everything after its heading."""
    from hivemind.summary import purpose_body

    return purpose_body(text)


def seeded_source(text: str) -> str | None:
    """Where a seeded purpose came from, while its Seeded line is still there."""
    match = _SEED_LINE.search(body(text))
    return match.group("source") if match else None


def fillable(text: str | None) -> bool:
    """True while purpose.md is missing (None), empty or the placeholder."""
    from hivemind.summary import looks_like_placeholder

    if text is None:
        return True
    found = body(text)
    if _SEED_LINE.search(found):
        return False  # seeded already, waiting for the first AI session
    return looks_like_placeholder(found)


def _path(root: Path) -> Path:
    return root / MEM_DIR / PURPOSE_FILE


def _text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8-sig") if path.is_file() else None
    except (OSError, UnicodeDecodeError):
        return None


def preview(root: Path) -> str | None:
    if not fillable(_text(_path(root))):
        return None
    found = find_purpose(root)
    return f"the purpose from {found[1]}" if found else None


def _heading(text: str | None, root: Path) -> str:
    """The file's own `# ` heading when it has one, else the usual one."""
    first = (text or "").lstrip().split("\n", 1)[0].rstrip()
    return first if re.match(r"^#\s", first) else purpose_heading(root)


def run(root: Path) -> int:
    """Write the purpose while purpose.md is fillable. Adds no events."""
    if not (root / MEM_DIR).is_dir():
        return 0
    path = _path(root)
    text = _text(path)
    if not fillable(text):
        return 0
    found = find_purpose(root)
    if found is None:
        return 0
    description, source = found
    path.write_text(
        f"{_heading(text, root)}\n\n{description}\n\n"
        f"{SEED_MARK}{source}: the first AI session checks it and deletes this line._\n",
        encoding="utf-8",
    )
    from hivemind.summary import regenerate_summary

    regenerate_summary(root)
    return 0


# ── the move out of PROJECT_MAP.md ──────────────────────────────────────


def section(map_text: str) -> str | None:
    """The body of an old project map's `## Project purpose`, or None."""
    match = _SECTION.search(map_text.replace("\r\n", "\n"))
    return match.group("body").strip() if match else None


def _settle(root: Path, map_text: str) -> bool:
    """Put the old map's purpose in purpose.md unless purpose.md already has
    one. True when purpose.md is in place afterwards (so the map may go)."""
    from hivemind.summary import looks_like_placeholder

    path = _path(root)
    current = _text(path)
    if path.exists() and current is None:
        return False  # there but unreadable: leave both alone
    if not fillable(current):
        return True  # a purpose someone wrote, or one hm init seeded
    old = section(map_text) or ""
    if old and not looks_like_placeholder(old):
        new = f"{_heading(current, root)}\n\n{old}\n"
    elif current is not None:
        return True  # the placeholder stays; there was nothing to copy
    else:
        new = initial_purpose(root)
    try:
        path.write_text(new, encoding="utf-8")
    except OSError:
        return False
    return True


def migrate_map(root: Path) -> bool:
    """Move the purpose out of `.hivemind/PROJECT_MAP.md` into purpose.md,
    then delete the old map; also delete the old `structure.json` cache.

    The map is deleted only once purpose.md holds the purpose (or the
    placeholder, when the map had none). Idempotent and quiet: True when the
    old map was moved and deleted (the cache goes without a word). Never
    raises for a file it cannot read or delete.
    """
    memory = Path(root) / MEM_DIR
    if not memory.is_dir():
        return False
    changed = False
    old_map = memory / PROJECT_MAP_FILE
    if old_map.is_file():
        text = _text(old_map)
        if text is not None and _settle(Path(root), text):
            try:
                old_map.unlink()
                changed = True
            except OSError:
                pass
    stale = memory / OLD_STRUCTURE_FILE
    if stale.is_file():
        try:
            stale.unlink()
        except OSError:
            pass
    return changed
