"""The code map: a project's files, what each defines, imports and uses.

`.hivemind/code_map.json` is derived from the code, never from memory, and
is safe to delete: the next read builds it again. Sessions read it through
the MCP tools (`get_project_map`, `find_symbol`, `who_uses`) or `hm map`,
so they don't have to search the code to find their way.

It is kept current in two ways. The PostToolUse hook re-reads the files an
edit changed (`update`). Every read first re-reads the files whose time or
size changed since the map was written, adds new ones and drops deleted
ones (`current`), which catches shell moves, git checkouts and the user's
own edits.

Python is read with `ast`: definitions (functions, classes, methods, module
variables), imports (packages, src layouts, relative imports, re-exported
names) and references resolved to the definition they name, including
`self.method` through base classes and names imported from other modules.
A call on an object of unknown type (`thing.save()`) is kept by method name
only and reported as "possibly". JavaScript and TypeScript are read by
pattern, so their references are matched by name. Other files are listed.

The file holds, per file, what was read from it (`files`), then what those
facts resolve to across the project: `imports` (file -> file) and `refs`
(where each definition is used, and from which function). A definition's id
is `path::qualified.name`; `path::` is the module itself.

INVARIANT: this module reads source files and writes only code_map.json. It
never reads or writes memory (events.jsonl, summary.md, plan.md).
Standard library only.
"""
from __future__ import annotations

import ast
import difflib
import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

VERSION = 1
MAP_FILE = "code_map.json"
MEM_DIR = ".hivemind"

# Directories that are never project structure (deps, caches, VCS, build output).
IGNORE_DIRS = {
    "node_modules", "venv", "env", "virtualenv", "__pycache__",
    "build", "dist", "target", "htmlcov", "coverage", "site-packages",
    "bower_components", "vendor",
}
# Files listed in the map. Only Python and JS/TS are read for definitions.
LISTED_EXT = {
    ".py", ".pyi", ".ipynb", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx",
    ".go", ".rs", ".rb", ".java", ".kt", ".swift", ".c", ".cc", ".cpp", ".h",
    ".hpp", ".cs", ".php", ".r", ".sql", ".sh", ".ps1", ".bat", ".cmd",
    ".html", ".css", ".scss", ".md", ".json", ".toml", ".yaml", ".yml", ".cfg",
    ".ini",
}
PY_EXT = {".py"}
JS_EXT = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"}
LANGS = {
    ".py": "python", ".pyi": "python", ".ipynb": "notebook", ".js": "javascript",
    ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".ts": "typescript", ".tsx": "typescript",
}
MAX_FILES = 5000
MAX_PARSE_BYTES = 1_000_000
DOC_CHARS = 100
SIG_CHARS = 160
# Below this, `current` does not walk the folder again (one MCP server
# answering several questions in a row).
RESCAN_SECONDS = 2.0


def map_path(root: Path) -> Path:
    return Path(root) / MEM_DIR / MAP_FILE


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def _first_line(doc: str | None) -> str:
    if not doc:
        return ""
    for line in doc.strip().splitlines():
        if line.strip():
            return _clip(line.strip(), DOC_CHARS)
    return ""


def is_test(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return (
        "/tests/" in f"/{path}" or "/test/" in f"/{path}"
        or name.startswith("test_") or name.endswith(("_test.py", "_spec.rb"))
        or ".test." in name or ".spec." in name or name == "conftest.py"
    )


# ── the walk ────────────────────────────────────────────────────────────


def scan(root: Path) -> dict[str, tuple[float, int]]:
    """Every listed file under `root`: posix-relative path -> (mtime, size)."""
    found: dict[str, tuple[float, int]] = {}
    pending = [("", str(root))]
    while pending and len(found) < MAX_FILES:
        rel, folder = pending.pop()
        try:
            with os.scandir(folder) as it:
                entries = sorted(it, key=lambda e: e.name.lower())
        except OSError:
            continue
        subdirs = []
        for entry in entries:
            name = entry.name
            if name.startswith("."):
                continue
            try:
                if entry.is_dir(follow_symlinks=False):
                    if name not in IGNORE_DIRS and not name.endswith(".egg-info"):
                        subdirs.append((rel + name + "/", entry.path))
                elif entry.is_file(follow_symlinks=False):
                    if os.path.splitext(name)[1].lower() in LISTED_EXT:
                        st = entry.stat(follow_symlinks=False)
                        found[rel + name] = (st.st_mtime, st.st_size)
                        if len(found) >= MAX_FILES:
                            break
            except OSError:
                continue
        pending.extend(reversed(subdirs))
    return found


# ── reading one file ────────────────────────────────────────────────────


def read_file(root: Path, rel: str, stamp: tuple[float, int] | None = None) -> dict:
    """What one file says, without looking at any other file."""
    path = Path(root) / rel
    if stamp is None:
        st = path.stat()
        stamp = (st.st_mtime, st.st_size)
    ext = os.path.splitext(rel)[1].lower()
    entry: dict = {"mtime": stamp[0], "size": stamp[1], "lang": LANGS.get(ext, ext.lstrip("."))}
    if stamp[1] > MAX_PARSE_BYTES:
        entry["skipped"] = "too large to read"
        return entry
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        entry["skipped"] = "unreadable"
        return entry
    entry["lines"] = text.count("\n") + (0 if text.endswith("\n") or not text else 1)
    if ext in PY_EXT:
        entry.update(_read_python(text))
    elif ext in JS_EXT:
        entry.update(_read_js(text))
    return entry


# Python ------------------------------------------------------------------


def _chain(node: ast.AST) -> str | None:
    """`a.b.c` for an attribute chain rooted at a plain name, else None."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def _unparse(node: ast.AST | None) -> str:
    if node is None:
        return ""
    try:
        return ast.unparse(node)
    except Exception:  # noqa: BLE001 - a signature is a nicety
        return "..."


def _signature(node) -> str:
    sig = f"({_unparse(node.args)})"
    if node.returns is not None:
        sig += f" -> {_unparse(node.returns)}"
    if isinstance(node, ast.AsyncFunctionDef):
        sig = "async " + sig
    return _clip(sig, SIG_CHARS)


def _bound_names(target: ast.AST) -> list[str]:
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, (ast.Tuple, ast.List)):
        return [n for t in target.elts for n in _bound_names(t)]
    return []


def _module_statements(body: list[ast.stmt]):
    """Module-level statements, looking inside if/try/with but not defs."""
    for stmt in body:
        yield stmt
        if isinstance(stmt, (ast.If, ast.Try, ast.With, ast.AsyncWith)):
            inner = list(getattr(stmt, "body", []))
            inner += list(getattr(stmt, "orelse", []))
            inner += list(getattr(stmt, "finalbody", []))
            for handler in getattr(stmt, "handlers", []):
                inner += list(handler.body)
            yield from _module_statements(inner)


class _Scope:
    __slots__ = ("qual", "kind", "params", "nested", "types")

    def __init__(self, qual: str, kind: str, params: set[str], nested: set[str],
                 types: dict[str, str] | None = None):
        self.qual, self.kind, self.params, self.nested = qual, kind, params, nested
        self.types = types or {}


def _type_chain(node: ast.AST | None) -> str | None:
    """The class an annotation names: `Store`, `mod.Store`, `Store | None`,
    `Optional[Store]`, `"Store"`. None for anything else."""
    if node is None:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        text = node.value.strip()
        return text if re.fullmatch(r"[A-Za-z_][\w.]*", text) else None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        sides = [s for s in (node.left, node.right) if not (isinstance(s, ast.Constant) and s.value is None)]
        return _type_chain(sides[0]) if len(sides) == 1 else None
    if isinstance(node, ast.Subscript) and (_chain(node.value) or "").rsplit(".", 1)[-1] == "Optional":
        return _type_chain(node.slice)
    return _chain(node)


def _local_types(node) -> dict[str, str]:
    """A function's names whose class is plain: annotated parameters, and
    locals set once from a call (`x = Store(...)`) or annotated. A name set
    to two different things is left out."""
    types: dict[str, str] = {}
    dropped: set[str] = set()

    def note(name: str, chain: str | None) -> None:
        if not chain or name in dropped:
            return
        if types.get(name, chain) != chain:
            dropped.add(name)
            types.pop(name, None)
            return
        types[name] = chain

    args = node.args
    for arg in args.posonlyargs + args.args + args.kwonlyargs:
        note(arg.arg, _type_chain(arg.annotation))
    pending = list(node.body)
    while pending:
        stmt = pending.pop()
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            value = stmt.value
            note(stmt.targets[0].id, _chain(value.func) if isinstance(value, ast.Call) else None)
            if not isinstance(value, ast.Call):
                dropped.add(stmt.targets[0].id)
                types.pop(stmt.targets[0].id, None)
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            note(stmt.target.id, _type_chain(stmt.annotation))
        for field in ("body", "orelse", "finalbody"):
            pending.extend(getattr(stmt, field, []) or [])
        for handler in getattr(stmt, "handlers", []) or []:
            pending.extend(handler.body)
    return types


def _nested_defs(body: list[ast.stmt]) -> set[str]:
    return {
        s.name for s in body
        if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    }


def _params(args: ast.arguments) -> set[str]:
    names = {a.arg for a in args.posonlyargs + args.args + args.kwonlyargs}
    if args.vararg:
        names.add(args.vararg.arg)
    if args.kwarg:
        names.add(args.kwarg.arg)
    return names


class _PythonReader(ast.NodeVisitor):
    def __init__(self, top: set[str]):
        self.top = top
        self.defs: list[dict] = []
        self.uses: set[tuple[str, str, int]] = set()
        self.calls: set[tuple[str, str, int]] = set()
        self.stack: list[_Scope] = []
        self.main = False

    # scope helpers
    def _scope(self) -> str:
        return self.stack[-1].qual if self.stack else ""

    def _typed(self, name: str) -> str | None:
        """The class a local name holds, when the function says plainly."""
        for scope in reversed(self.stack):
            if scope.kind != "function":
                continue
            if name in scope.types:
                return scope.types[name]
            if name in scope.params or name in scope.nested:
                return None
        return None

    def _known(self, name: str) -> bool:
        for scope in reversed(self.stack):
            if name in scope.nested:
                return True
            if scope.kind == "function" and name in scope.params:
                return False
        return name in self.top

    def _use(self, chain: str, line: int) -> None:
        self.uses.add((self._scope(), chain, line))

    # definitions
    def _define(self, node, kind: str, **extra) -> str:
        parent = self._scope()
        qual = f"{parent}.{node.name}" if parent else node.name
        entry = {"name": qual, "kind": kind, "line": node.lineno,
                 "end": getattr(node, "end_lineno", node.lineno) or node.lineno}
        doc = _first_line(ast.get_docstring(node))
        if doc:
            entry["doc"] = doc
        entry.update({k: v for k, v in extra.items() if v})
        self.defs.append(entry)
        return qual

    def _function(self, node) -> None:
        in_class = bool(self.stack) and self.stack[-1].kind == "class"
        decorators = [_clip(_unparse(d), 60) for d in node.decorator_list]
        for d in node.decorator_list:
            self.visit(d)
        for default in node.args.defaults + [d for d in node.args.kw_defaults if d]:
            self.visit(default)
        for arg in node.args.posonlyargs + node.args.args + node.args.kwonlyargs:
            if arg.annotation is not None:
                self.visit(arg.annotation)
        if node.returns is not None:
            self.visit(node.returns)
        qual = self._define(node, "method" if in_class else "function",
                            sig=_signature(node), decorators=decorators)
        self.stack.append(_Scope(qual, "function", _params(node.args), _nested_defs(node.body),
                                 _local_types(node)))
        for stmt in node.body:
            self.visit(stmt)
        self.stack.pop()

    visit_FunctionDef = _function
    visit_AsyncFunctionDef = _function

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        for d in node.decorator_list:
            self.visit(d)
        bases = []
        for base in node.bases:
            self.visit(base)
            chain = _chain(base)
            if chain:
                bases.append(chain)
        for kw in node.keywords:
            self.visit(kw.value)
        sig = f"({', '.join(_unparse(b) for b in node.bases)})" if node.bases else ""
        qual = self._define(node, "class", sig=_clip(sig, SIG_CHARS), bases=bases)
        self.stack.append(_Scope(qual, "class", set(), _nested_defs(node.body)))
        for stmt in node.body:
            self.visit(stmt)
        self.stack.pop()

    def _assign(self, node, targets: list[ast.AST]) -> None:
        if not self.stack:
            for target in targets:
                for name in _bound_names(target):
                    self.defs.append({"name": name, "kind": "variable",
                                      "line": node.lineno, "end": node.end_lineno or node.lineno})
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        self._assign(node, node.targets)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if node.value is not None:
            self._assign(node, [node.target])
        else:
            self.generic_visit(node)

    def visit_If(self, node: ast.If) -> None:
        if not self.stack and _unparse(node.test).replace("'", '"') == '__name__ == "__main__"':
            self.main = True
        self.generic_visit(node)

    # imports bind names; they are collected separately
    def visit_Import(self, node: ast.Import) -> None:
        return

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        return

    # references
    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, ast.Load) and self._known(node.id):
            self._use(node.id, node.lineno)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        chain = _chain(node)
        if chain and isinstance(node.ctx, ast.Load):
            head, _, rest = chain.partition(".")
            if head in ("self", "cls") or self._known(head):
                self._use(chain, node.lineno)
                return
            typed = self._typed(head)
            if typed:  # an instance: `Store().save` stands for its method
                self._use(f"{typed}().{rest}", node.lineno)
                return
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        if isinstance(func, ast.Attribute):
            chain = _chain(func)
            head = chain.split(".", 1)[0] if chain else ""
            if not chain or not (head in ("self", "cls") or self._known(head) or self._typed(head)):
                self.calls.add((self._scope(), func.attr, node.lineno))
        self.generic_visit(node)


def _read_python(text: str) -> dict:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return {"error": "could not parse"}
    imports: list[list] = []
    top: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(["import", alias.name, "", alias.asname or "", node.lineno])
                top.add(alias.asname or alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom):
            module = "." * (node.level or 0) + (node.module or "")
            for alias in node.names:
                imports.append(["from", module, alias.name, alias.asname or "", node.lineno])
                if alias.name != "*":
                    top.add(alias.asname or alias.name)
    for stmt in _module_statements(tree.body):
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            top.add(stmt.name)
        elif isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                top.update(_bound_names(target))
        elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
            top.update(_bound_names(stmt.target))
    reader = _PythonReader(top)
    try:
        reader.visit(tree)
    except RecursionError:
        return {"error": "too deeply nested"}
    out: dict = {"imports": imports, "defs": reader.defs,
                 "uses": sorted([list(u) for u in reader.uses], key=lambda u: (u[2], u[1])),
                 "calls": sorted([list(c) for c in reader.calls], key=lambda c: (c[2], c[1]))}
    doc = _first_line(ast.get_docstring(tree))
    if doc:
        out["doc"] = doc
    if reader.main:
        out["main"] = True
    return out


# JavaScript / TypeScript (by pattern) --------------------------------------

_JS_KEYWORDS = set("""
abstract arguments as async await boolean break byte case catch char class const
constructor continue debugger declare default delete do double else enum eval export
extends false final finally float for from function get goto if implements import in
instanceof int interface let long module namespace native new null of package private
protected public readonly require return set short static super switch synchronized
this throw throws transient true try type typeof undefined var void volatile while
with yield window document console Math JSON Object Array String Number Boolean Date
Promise Error RegExp Map Set Symbol parseInt parseFloat isNaN setTimeout clearTimeout
setInterval clearInterval NaN Infinity
""".split())

_IDENT = r"[A-Za-z_$][\w$]*"
_JS_DEFS = [
    (re.compile(rf"\bfunction\s*\*?\s*({_IDENT})\s*\("), "function"),
    (re.compile(rf"\bclass\s+({_IDENT})"), "class"),
    (re.compile(rf"\b(?:interface|enum)\s+({_IDENT})"), "type"),
    (re.compile(rf"\btype\s+({_IDENT})\s*(?:<[^>]*>)?\s*="), "type"),
    (re.compile(rf"\b(?:const|let|var)\s+({_IDENT})\s*(?::[^=]+)?=\s*(?:async\s+)?(?:function\b|\([^()]*\)\s*(?::[^=]+)?=>|{_IDENT}\s*=>)"), "function"),
    (re.compile(rf"(?<![\w$.])({_IDENT}(?:\.{_IDENT})+)\s*=\s*(?:async\s+)?(?:function\b|\([^()]*\)\s*=>|{_IDENT}\s*=>)"), "method"),
    (re.compile(rf"(?<![\w$.])({_IDENT})\s*:\s*(?:async\s+)?(?:function\b|\([^()]*\)\s*=>)"), "method"),
]
_JS_CLASS_METHOD = re.compile(
    rf"^\s*(?:(?:public|private|protected|static|async|get|set|readonly)\s+)*({_IDENT})\s*\([^()]*\)\s*(?::[^{{]+)?\{{",
    re.M,
)
_JS_TOP_VAR = re.compile(rf"\b(?:const|let|var)\s+({_IDENT})\s*(?::[^=;]+)?=")
_JS_IMPORT = re.compile(
    r"""(?:\bimport\s+(?:[^'"`;]*?\bfrom\s*)?|\bexport\s+[^'"`;]*?\bfrom\s*|\brequire\s*\(\s*|\bimport\s*\(\s*)(['"])([^'"\n]+)\1"""
)
_NOT_METHODS = {"if", "for", "while", "switch", "catch", "function", "return", "with", "else"}


def _strip_js(text: str) -> tuple[str, list[tuple[int, str]]]:
    """Comments and string contents blanked (line breaks kept), plus the
    module specifiers of import/require (their strings would be blanked)."""
    specs = [(text.count("\n", 0, m.start()) + 1, m.group(2)) for m in _JS_IMPORT.finditer(text)]
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        elif c == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append(re.sub(r"[^\n]", " ", text[i:j]))
            i = j
        elif c in "'\"`":
            j = i + 1
            while j < n and text[j] != c:
                if text[j] == "\\":
                    j += 1
                elif text[j] == "\n" and c != "`":
                    break
                j += 1
            j = min(j + 1, n)
            out.append(c + re.sub(r"[^\n]", " ", text[i + 1:j - 1]) + (c if j - 1 > i else ""))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out), specs


def _match_brace(text: str, start: int) -> int:
    """Index just past the `}` closing the first `{` at or after `start`."""
    i = text.find("{", start)
    if i < 0:
        return start
    depth = 0
    for j in range(i, len(text)):
        ch = text[j]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return j + 1
    return len(text)


def _read_js(text: str) -> dict:
    if text.count("\n") < len(text) / 2000:  # minified: one huge line
        return {"skipped": "minified"}
    code, specs = _strip_js(text)
    starts = [0]
    for m in re.finditer("\n", code):
        starts.append(m.end())

    def line_of(pos: int) -> int:
        lo, hi = 0, len(starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if starts[mid] <= pos:
                lo = mid
            else:
                hi = mid - 1
        return lo + 1

    depth_at = []
    depth = 0
    for ch in code:
        depth_at.append(depth)
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth = max(0, depth - 1)

    found: dict[tuple[str, int], dict] = {}
    spans: list[tuple[int, int, str]] = []
    for pattern, kind in _JS_DEFS:
        for m in pattern.finditer(code):
            name = m.group(1)
            if name in _JS_KEYWORDS and "." not in name:
                continue
            line = line_of(m.start(1))
            key = (name, line)
            if key in found:
                continue
            if kind not in ("function", "class", "method"):
                end = m.end()
            elif m.group(0).rstrip().endswith("=>") and not code[m.end():].lstrip().startswith("{"):
                # an arrow function without braces: its expression only
                newline = code.find("\n", m.end())
                end = len(code) if newline < 0 else newline
            else:
                end = _match_brace(code, m.end())
            found[key] = {"name": name, "kind": kind, "line": line, "end": line_of(max(end - 1, m.start()))}
            spans.append((m.start(1), end, name))
            if kind == "class":
                body_start = code.find("{", m.end())
                if 0 <= body_start < end:
                    body = code[body_start + 1:end - 1]
                    for mm in _JS_CLASS_METHOD.finditer(body):
                        mname = mm.group(1)
                        if mname in _NOT_METHODS:
                            continue
                        pos = body_start + 1 + mm.start(1)
                        if depth_at[pos] != depth_at[body_start] + 1:
                            continue
                        mend = _match_brace(code, body_start + 1 + mm.end() - 1)
                        mline = line_of(pos)
                        qual = f"{name}.{mname}"
                        found[(qual, mline)] = {"name": qual, "kind": "method", "line": mline,
                                                "end": line_of(max(mend - 1, pos))}
                        spans.append((pos, mend, qual))
    for m in _JS_TOP_VAR.finditer(code):
        name = m.group(1)
        if depth_at[m.start()] == 0 and not any(k[0] == name for k in found):
            line = line_of(m.start(1))
            found[(name, line)] = {"name": name, "kind": "variable", "line": line, "end": line}
    defs = sorted(found.values(), key=lambda d: (d["line"], d["name"]))
    spans.sort(key=lambda s: (s[0], -s[1]))

    def scope_of(pos: int) -> str:
        best = ""
        best_len = None
        for start, end, name in spans:
            if start > pos:
                break
            if start <= pos < end and (best_len is None or end - start < best_len):
                best, best_len = name, end - start
        return best

    def_lines = {(d["name"].rsplit(".", 1)[-1], d["line"]) for d in defs}
    import_lines = {line for line, _spec in specs}
    words: dict[tuple[str, str], list[int]] = {}
    for m in re.finditer(_IDENT, code):
        word = m.group(0)
        if word in _JS_KEYWORDS or word[0].isdigit():
            continue
        line = line_of(m.start())
        if (word, line) in def_lines or line in import_lines:
            continue
        lines = words.setdefault((scope_of(m.start()) if spans else "", word), [])
        if not lines or lines[-1] != line:
            lines.append(line)
    out: dict = {"defs": defs, "words": [[s, w, lines] for (s, w), lines in sorted(words.items())]}
    if specs:
        out["imports"] = [["import", spec, "", "", line] for line, spec in specs]
    return out


# ── resolving facts across the project ─────────────────────────────────


def _module_layout(py_files: list[str]) -> tuple[dict[str, list[str]], dict[str, str]]:
    """Module name -> files, and file -> its source root."""
    init_dirs = {p.rsplit("/", 1)[0] if "/" in p else "" for p in py_files if p.rsplit("/", 1)[-1] == "__init__.py"}
    modules: dict[str, list[str]] = {}
    roots: dict[str, str] = {}
    for path in py_files:
        parts = path.split("/")
        dirs, stem = parts[:-1], parts[-1][:-3]
        k = len(dirs)
        while k > 0 and "/".join(dirs[:k]) in init_dirs:
            k -= 1
        package = dirs[k:]
        roots[path] = "/".join(dirs[:k])
        name = ".".join(package + ([] if stem == "__init__" else [stem]))
        if name:
            modules.setdefault(name, []).append(path)
        # dotted path suffixes (2+ parts) for namespace packages and scripts
        dotted = dirs + ([] if stem == "__init__" else [stem])
        for j in range(len(dotted) - 1):
            suffix = ".".join(dotted[j:])
            if suffix != name and suffix.count(".") >= 1:
                modules.setdefault("~" + suffix, []).append(path)
    return modules, roots


def _shared(a: str, b: str) -> int:
    n = 0
    for x, y in zip(a.split("/"), b.split("/")):
        if x != y:
            break
        n += 1
    return n


class _Resolver:
    def __init__(self, files: dict[str, dict]):
        self.files = files
        self.py = sorted(p for p, f in files.items() if f.get("lang") == "python" and p.endswith(".py"))
        self.py_set = set(self.py)
        self.modules, self.roots = _module_layout(self.py)
        self.defs: dict[str, dict[str, dict]] = {
            p: {d["name"]: d for d in (f.get("defs") or [])} for p, f in files.items()
        }
        self._bindings: dict[str, dict[str, tuple]] = {}
        self._busy: set[str] = set()

    # modules
    def module(self, importer: str, spec: str) -> str | None:
        level = len(spec) - len(spec.lstrip("."))
        name = spec[level:]
        if level:
            base = importer.split("/")[:-1]
            up = level - 1
            if up > len(base):
                return None
            base = base[: len(base) - up]
            return self._by_path(base + (name.split(".") if name else []))
        if not name:
            return None
        candidates = self.modules.get(name) or self.modules.get("~" + name) or []
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]
        root = self.roots.get(importer)
        return max(candidates, key=lambda c: (self.roots.get(c) == root, _shared(c, importer), c))

    def _by_path(self, parts: list[str]) -> str | None:
        joined = "/".join(parts)
        for candidate in ((joined + ".py") if joined else None, (joined + "/__init__.py") if joined else "__init__.py"):
            if candidate and candidate in self.py_set:
                return candidate
        return None

    def submodule(self, importer: str, spec: str, name: str) -> str | None:
        if spec.endswith("."):
            return self.module(importer, spec + name)
        return self.module(importer, f"{spec}.{name}")

    # names bound by imports
    def bindings(self, path: str) -> dict[str, tuple]:
        if path in self._bindings:
            return self._bindings[path]
        if path in self._busy:
            return {}
        self._busy.add(path)
        bound: dict[str, tuple] = {}
        for kind, spec, name, alias, _line in self.files.get(path, {}).get("imports") or []:
            if kind == "import":
                if alias:
                    target = self.module(path, spec)
                    if target:
                        bound.setdefault(alias, ("mod", target))
                else:
                    head = spec.split(".", 1)[0]
                    if self.module(path, head) or self.module(path, spec):
                        bound.setdefault(head, ("pkg", head))
            elif name == "*":
                target = self.module(path, spec)
                if target:
                    for qual in self.defs.get(target, {}):
                        if "." not in qual and not qual.startswith("_"):
                            bound.setdefault(qual, ("sym", target, qual))
            else:
                key = alias or name
                if key in bound:
                    continue
                resolved = self._from(path, spec, name)
                if resolved:
                    bound[key] = resolved
        self._busy.discard(path)
        self._bindings[path] = bound
        return bound

    def _from(self, path: str, spec: str, name: str, depth: int = 0) -> tuple | None:
        target = self.module(path, spec)
        if target and name in self.defs.get(target, {}):
            return ("sym", target, name)
        sub = self.submodule(path, spec, name)
        if sub:
            return ("mod", sub)
        if target and depth < 4:
            again = self.bindings(target).get(name)
            if again:
                return again
            return ("mod", target)
        return None

    # references
    def resolve(self, path: str, scope: str, chain: str) -> str | None:
        if "()." in chain:  # a method of an instance of a known class
            cls_chain, _, rest = chain.partition("().")
            owner = self.resolve(path, scope, cls_chain)
            if not owner:
                return None
            owner_path, owner_qual = owner.split("::", 1)
            if not owner_qual or self.defs.get(owner_path, {}).get(owner_qual, {}).get("kind") != "class":
                return None
            return self._member(owner_path, owner_qual, rest.split("."), 0)
        parts = chain.split(".")
        head = parts[0]
        defs = self.defs.get(path, {})
        if head in ("self", "cls"):
            owner = self._class_of(path, scope)
            if owner and len(parts) > 1:
                return self._member(path, owner, parts[1:], 0)
            return None
        scope_parts = scope.split(".") if scope else []
        for k in range(len(scope_parts), 0, -1):
            qual = ".".join(scope_parts[:k] + [head])
            if qual in defs:
                return self._descend(path, qual, parts[1:])
        if head in defs:
            return self._descend(path, head, parts[1:])
        bound = self.bindings(path).get(head)
        if bound:
            return self._through(path, bound, parts[1:])
        return None

    def _class_of(self, path: str, scope: str) -> str | None:
        defs = self.defs.get(path, {})
        parts = scope.split(".") if scope else []
        for k in range(len(parts), 0, -1):
            qual = ".".join(parts[:k])
            if defs.get(qual, {}).get("kind") == "class":
                return qual
        return None

    def _descend(self, path: str, qual: str, rest: list[str]) -> str:
        defs = self.defs.get(path, {})
        for i, part in enumerate(rest):
            nxt = f"{qual}.{part}"
            if nxt in defs:
                qual = nxt
                continue
            if defs.get(qual, {}).get("kind") == "class":
                found = self._member(path, qual, rest[i:], 0, own=False)
                if found:
                    return found
            break
        return f"{path}::{qual}"

    def _member(self, path: str, owner: str, rest: list[str], depth: int, own: bool = True) -> str | None:
        defs = self.defs.get(path, {})
        if own:
            qual = f"{owner}.{rest[0]}"
            if qual in defs:
                return self._descend(path, qual, rest[1:])
        if depth >= 5:
            return None
        parent = owner.rsplit(".", 1)[0] if "." in owner else ""
        for base in defs.get(owner, {}).get("bases") or []:
            target = self.resolve(path, parent, base)
            if not target:
                continue
            base_path, base_qual = target.split("::", 1)
            if base_qual and self.defs.get(base_path, {}).get(base_qual, {}).get("kind") == "class":
                found = self._member(base_path, base_qual, rest, depth + 1)
                if found:
                    return found
        return None

    def _through(self, path: str, bound: tuple, rest: list[str]) -> str | None:
        if bound[0] == "sym":
            _, target, qual = bound
            if qual in self.defs.get(target, {}):
                return self._descend(target, qual, rest)
            return f"{target}::"
        if bound[0] == "pkg":
            parts = [bound[1]] + rest
            for k in range(len(parts), 0, -1):
                target = self.module(path, ".".join(parts[:k]))
                if target:
                    return self._in_module(target, parts[k:], 0)
            return None
        return self._in_module(bound[1], rest, 0)

    def _in_module(self, target: str, rest: list[str], depth: int) -> str:
        if not rest:
            return f"{target}::"
        defs = self.defs.get(target, {})
        if rest[0] in defs:
            return self._descend(target, rest[0], rest[1:])
        if depth < 4:
            again = self.bindings(target).get(rest[0])
            if again:
                found = self._through(target, again, rest[1:])
                if found:
                    return found
        return f"{target}::"


def resolve(files: dict[str, dict]) -> tuple[list[list], list[list]]:
    """The import edges (file -> file) and references (where each
    definition is used) that the per-file facts add up to."""
    r = _Resolver(files)
    imports: list[list] = []
    refs: list[list] = []
    seen_edges: set[tuple[str, str]] = set()
    for path in r.py:
        entry = files[path]
        for kind, spec, name, alias, line in entry.get("imports") or []:
            targets = []
            if kind == "import":
                targets.append(r.module(path, spec))
            elif name == "*":
                targets.append(r.module(path, spec))
            else:
                bound = r._from(path, spec, name)
                if bound:
                    targets.append(bound[1])
            for target in targets:
                if target and target != path and (path, target) not in seen_edges:
                    seen_edges.add((path, target))
                    imports.append([path, target, line])
        for scope, chain, line in entry.get("uses") or []:
            target = r.resolve(path, scope, chain)
            if target and not (target == f"{path}::{scope}" and scope):
                refs.append([path, scope, target, line, ""])
    # JS/TS: import edges by relative path, references by name
    js = sorted(p for p, f in files.items() if f.get("lang") in ("javascript", "typescript"))
    js_set = set(js)
    names: dict[str, list[str]] = {}
    for path in js:
        for d in files[path].get("defs") or []:
            names.setdefault(d["name"].rsplit(".", 1)[-1], []).append(f"{path}::{d['name']}")
    for path in js:
        entry = files[path]
        base = path.rsplit("/", 1)[0] if "/" in path else ""
        for _kind, spec, _name, _alias, line in entry.get("imports") or []:
            if not spec.startswith("."):
                continue
            joined = os.path.normpath(os.path.join(base, spec)).replace("\\", "/")
            for candidate in [joined] + [joined + e for e in (".js", ".ts", ".tsx", ".jsx", ".mjs")] + [joined + "/index" + e for e in (".js", ".ts")]:
                if candidate in js_set and candidate != path:
                    if (path, candidate) not in seen_edges:
                        seen_edges.add((path, candidate))
                        imports.append([path, candidate, line])
                    break
        own = {d["name"].rsplit(".", 1)[-1]: f"{path}::{d['name']}" for d in entry.get("defs") or []}
        for scope, word, lines in entry.get("words") or []:
            if word in own:
                targets = [own[word]]
            else:
                targets = [t for t in names.get(word, []) if not t.startswith(path + "::")]
                if len(targets) > 3:
                    continue
            for target in targets:
                if target == f"{path}::{scope}":
                    continue
                for line in lines:
                    refs.append([path, scope, target, line, "~"])
    return imports, refs


# ── the map file ────────────────────────────────────────────────────────


def _assemble(root: Path, files: dict[str, dict]) -> dict:
    imports, refs = resolve(files)
    symbols = sum(len(f.get("defs") or []) for f in files.values())
    return {
        "version": VERSION,
        "generated": datetime.now(timezone.utc).isoformat(),
        "root": Path(root).resolve().name,
        "stats": {"files": len(files), "symbols": symbols, "imports": len(imports), "references": len(refs)},
        "files": dict(sorted(files.items())),
        "imports": imports,
        "refs": refs,
    }


def build(root: Path) -> dict:
    """Read every listed file under `root` and resolve the whole map."""
    root = Path(root)
    files = {rel: read_file(root, rel, stamp) for rel, stamp in scan(root).items()}
    return _assemble(root, files)


def load(root: Path) -> dict | None:
    """The map as last written, or None when there is none (or it is from
    another version of this module)."""
    try:
        data = json.loads(map_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != VERSION or not isinstance(data.get("files"), dict):
        return None
    return data


def save(root: Path, data: dict) -> Path:
    """Write atomically: a reader never sees half a file."""
    out = map_path(root)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f"{out.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    for attempt in range(5):
        try:
            os.replace(tmp, out)
            return out
        except PermissionError:  # Windows: a reader has it open
            time.sleep(0.05 * (attempt + 1))
    tmp.unlink(missing_ok=True)
    return out


def write(root: Path) -> tuple[Path, dict]:
    data = build(root)
    return save(root, data), data


def refresh(root: Path, data: dict | None = None) -> tuple[dict, bool]:
    """The map brought up to date with the files on disk; True if it changed."""
    root = Path(root)
    data = data if data is not None else load(root)
    if data is None:
        data = build(root)
        save(root, data)
        return data, True
    on_disk = scan(root)
    files = dict(data["files"])
    changed = False
    for rel in list(files):
        if rel not in on_disk:
            del files[rel]
            changed = True
    for rel, stamp in on_disk.items():
        old = files.get(rel)
        if old is None or old.get("mtime") != stamp[0] or old.get("size") != stamp[1]:
            files[rel] = read_file(root, rel, stamp)
            changed = True
    if not changed:
        return data, False
    data = _assemble(root, files)
    save(root, data)
    return data, True


def update(root: Path, paths: list[str]) -> bool:
    """Re-read the given files (absolute or root-relative) in an existing
    map. The PostToolUse hook calls this after an edit. A project with no
    map yet is left alone: its first read builds the whole map."""
    root = Path(root).resolve()
    data = load(root)
    if data is None:
        return False
    files = dict(data["files"])
    changed = False
    for raw in paths:
        p = Path(raw)
        try:
            rel = (p if p.is_absolute() else root / p).resolve().relative_to(root).as_posix()
        except (ValueError, OSError):
            continue
        parts = rel.split("/")
        if any(part.startswith(".") or part in IGNORE_DIRS for part in parts[:-1]) or parts[-1].startswith("."):
            continue
        if os.path.splitext(rel)[1].lower() not in LISTED_EXT:
            continue
        full = root / rel
        if full.is_file():
            files[rel] = read_file(root, rel)
            changed = True
        elif rel in files:
            del files[rel]
            changed = True
    if changed:
        save(root, _assemble(root, files))
    return changed


# ── asking the map ──────────────────────────────────────────────────────

_CACHE: dict[str, tuple[float, "CodeMap"]] = {}
_LOCK = threading.Lock()


def current(root: Path, rescan: bool = True) -> "CodeMap":
    """The project's map, refreshed from disk first (at most every
    RESCAN_SECONDS in one process)."""
    key = os.path.normcase(str(Path(root).resolve()))
    with _LOCK:
        cached = _CACHE.get(key)
        now = time.monotonic()
        if cached and (not rescan or now - cached[0] < RESCAN_SECONDS):
            return cached[1]
        data, _changed = refresh(Path(root), cached[1].data if cached else None)
        if cached and data is cached[1].data:
            code_map = cached[1]
        else:
            code_map = CodeMap(data)
        _CACHE[key] = (now, code_map)
        return code_map


def forget_cache() -> None:
    with _LOCK:
        _CACHE.clear()


class CodeMap:
    """Questions about one project's code, answered from its map."""

    def __init__(self, data: dict):
        self.data = data
        self.files: dict[str, dict] = data["files"]
        self.defs: dict[str, dict] = {}
        self.by_name: dict[str, list[str]] = {}
        for path, entry in self.files.items():
            for d in entry.get("defs") or []:
                ident = f"{path}::{d['name']}"
                self.defs[ident] = {**d, "path": path}
                self.by_name.setdefault(d["name"].rsplit(".", 1)[-1].lower(), []).append(ident)
        self.used_by: dict[str, list[list]] = {}
        self.uses: dict[str, list[list]] = {}
        for ref in data.get("refs") or []:
            path, scope, target, line, how = ref
            self.used_by.setdefault(target, []).append(ref)
            self.uses.setdefault(f"{path}::{scope}", []).append(ref)
        self.imports_of: dict[str, list[str]] = {}
        self.imported_by: dict[str, list[str]] = {}
        for src, tgt, _line in data.get("imports") or []:
            self.imports_of.setdefault(src, []).append(tgt)
            self.imported_by.setdefault(tgt, []).append(src)
        self._calls: dict[str, list[tuple[str, str, int]]] | None = None
        self._packages: set[str] | None = None

    def packages(self) -> set[str]:
        """Top-level names a Python import of this project starts with."""
        if self._packages is None:
            py = [p for p, f in self.files.items() if f.get("lang") == "python" and p.endswith(".py")]
            modules, _roots = _module_layout(py)
            self._packages = {m.split(".", 1)[0] for m in modules if not m.startswith("~")}
        return self._packages

    # lookups -------------------------------------------------------------

    def possible_calls(self, name: str) -> list[tuple[str, str, int]]:
        """Calls `x.name(...)` on objects of unknown type, by method name."""
        if self._calls is None:
            calls: dict[str, list[tuple[str, str, int]]] = {}
            for path, entry in self.files.items():
                for scope, attr, line in entry.get("calls") or []:
                    calls.setdefault(attr, []).append((path, scope, line))
            self._calls = calls
        return self._calls.get(name, [])

    def file_of(self, text: str) -> str | None:
        """A file path as given (relative, absolute, Windows) or a unique tail."""
        t = text.strip().replace("\\", "/").strip("/")
        if t in self.files:
            return t
        root_name = self.data.get("root") or ""
        if root_name and f"/{root_name}/" in f"/{t}":
            tail = t.split(f"{root_name}/", 1)[-1]
            if tail in self.files:
                return tail
        ends = [p for p in self.files if p.endswith("/" + t) or p == t]
        if len(ends) == 1:
            return ends[0]
        if not ends and "/" in t:
            for p in self.files:
                if t.endswith("/" + p):
                    return p
        return None

    def folder_of(self, text: str) -> str | None:
        t = text.strip().replace("\\", "/").strip("/")
        if not t or t == ".":
            return ""
        prefix = t + "/"
        if any(p.startswith(prefix) for p in self.files):
            return t
        hits = {p[: p.find(f"/{t}/") + len(t) + 1] for p in self.files if f"/{t}/" in f"/{p}"}
        hits = {h.lstrip("/") for h in hits}
        return hits.pop() if len(hits) == 1 else None

    def find(self, name: str, limit: int = 12) -> list[str]:
        """Definition ids for a name: `func`, `Class.method`, `path::qual`."""
        name = name.strip().strip("()")
        if "::" in name:
            path, qual = name.split("::", 1)
            path = self.file_of(path) or path
            ident = f"{path}::{qual}"
            return [ident] if ident in self.defs else []
        last = name.rsplit(".", 1)[-1].lower()
        ids = self.by_name.get(last, [])
        if "." in name:
            exact = [i for i in ids if i.split("::", 1)[1].lower().endswith(name.lower())]
            ids = exact or ids
        if ids:
            return sorted(ids, key=self._rank)[:limit]
        keys = list(self.by_name)
        close = difflib.get_close_matches(last, keys, n=6, cutoff=0.75)
        sub = [k for k in keys if last in k and k not in close][:6]
        found = [i for k in close + sub for i in self.by_name[k]]
        return sorted(found, key=self._rank)[:limit]

    def _rank(self, ident: str) -> tuple:
        d = self.defs.get(ident, {})
        return (is_test(d.get("path", "")), d.get("kind") == "variable", -len(self.used_by.get(ident, [])), ident)

    def users_of_file(self, path: str) -> dict[str, list[list]]:
        """References into a file, by target."""
        out: dict[str, list[list]] = {}
        prefix = f"{path}::"
        for target, refs in self.used_by.items():
            if target.startswith(prefix):
                outside = [r for r in refs if r[0] != path]
                if outside:
                    out[target] = outside
        return out

    def impact(self, ident: str, depth: int) -> list[tuple[int, str, list[list]]]:
        """(distance, user, refs) for everything that uses `ident`, then what
        uses those, up to `depth` steps. A user is `path::scope`."""
        seen = {ident}
        frontier = [ident]
        out: list[tuple[int, str, list[list]]] = []
        for distance in range(1, depth + 1):
            nxt: list[str] = []
            for target in frontier:
                groups: dict[str, list[list]] = {}
                for ref in self.used_by.get(target, []):
                    groups.setdefault(f"{ref[0]}::{ref[1]}", []).append(ref)
                if target.endswith("::"):  # a module: its importers count too
                    path = target[:-2]
                    for src in self.imported_by.get(path, []):
                        groups.setdefault(f"{src}::", [])
                for user, refs in groups.items():
                    if user in seen:
                        continue
                    seen.add(user)
                    out.append((distance, user, refs))
                    nxt.append(user)
            frontier = nxt
            if not frontier:
                break
        return out


# ── answers in words (MCP tools and `hm map`) ──────────────────────────

ASK = (
    'Ask more: get_project_map("<folder or file>") for a folder\'s files or a '
    'file\'s outline, find_symbol("<name>") for where something is defined, '
    'who_uses("<name or file>", depth=2) for what depends on it.'
)
_LINES = 80


def _n(count: int, word: str) -> str:
    return f"{count:,} {word}{'' if count == 1 else 's'}"


def _when(data: dict) -> str:
    stamp = str(data.get("generated") or "")
    return stamp[:16].replace("T", " ") + " UTC" if stamp else "unknown"


def _folders(paths: list[str]) -> dict[str, int]:
    """Folder -> number of files under it (at any depth)."""
    counts: dict[str, int] = {}
    for p in paths:
        parts = p.split("/")[:-1]
        for k in range(1, len(parts) + 1):
            key = "/".join(parts[:k])
            counts[key] = counts.get(key, 0) + 1
    return counts


def _site(cm: CodeMap, ident: str) -> str:
    d = cm.defs.get(ident)
    if not d:
        path, qual = ident.split("::", 1)
        return path if not qual else f"{path} {qual}"
    span = f"{d['line']}" if d.get("end", d["line"]) == d["line"] else f"{d['line']}-{d['end']}"
    return f"{d['path']}:{span}"


def _def_line(cm: CodeMap, ident: str, indent: str = "") -> str:
    d = cm.defs[ident]
    users = cm.used_by.get(ident, [])
    files = {u[0] for u in users}
    used = f" · used {_n(len(users), 'time')} in {_n(len(files), 'file')}" if users else ""
    doc = f" - {d['doc']}" if d.get("doc") else ""
    sig = d.get("sig", "") if d["kind"] != "class" else d.get("sig", "")
    return f"{indent}L{d['line']} {d['kind']} {d['name']}{sig}{doc}{used}"


def _open_folders(counts: dict[str, int], weight: dict[str, int], budget: int) -> list[str]:
    """The top folders, then the subfolders of the heaviest (most
    definitions, then most files) until `budget` lines are used."""
    children: dict[str, list[str]] = {}
    for f in counts:
        parent = f.rsplit("/", 1)[0] if "/" in f else ""
        children.setdefault(parent, []).append(f)
    shown = set(children.get("", []))
    opened: set[str] = set()
    while True:
        closed = [f for f in shown if f not in opened and children.get(f) and weight.get(f)]
        if not closed:
            break
        best = max(closed, key=lambda f: (weight.get(f, 0), counts[f], f))
        kids = children[best]
        if len(shown) + len(kids) > budget:
            break
        opened.add(best)
        shown.update(kids)
    return sorted(shown)


def overview(cm: CodeMap) -> str:
    data, files = cm.data, cm.files
    stats = data.get("stats", {})
    lines = [
        f"Code map of {data.get('root', 'the project')}: {_n(len(files), 'file')}, "
        f"{_n(stats.get('symbols', len(cm.defs)), 'definition')}, "
        f"{_n(stats.get('imports', 0), 'import link')}, "
        f"{_n(stats.get('references', 0), 'reference')} (as of {_when(data)}; it follows every edit).",
    ]
    counts = _folders(list(files))
    defs_in = _folders([cm.defs[i]["path"] for i in cm.defs])
    shown = _open_folders(counts, defs_in, 22)
    top_files = sorted(p for p in files if "/" not in p)
    lines.append("Folders (files under each; the busiest opened):")
    for f in shown:
        extra = f", {_n(defs_in[f], 'definition')}" if defs_in.get(f) else ""
        lines.append(f"  {'  ' * f.count('/')}{f}/ - {_n(counts[f], 'file')}{extra}")
    if top_files:
        lines.append("At the top: " + ", ".join(top_files[:12]) + (" ..." if len(top_files) > 12 else ""))
    langs: dict[str, int] = {}
    for f in files.values():
        langs[f.get("lang") or "other"] = langs.get(f.get("lang") or "other", 0) + 1
    lines.append("Languages: " + ", ".join(f"{k} {v}" for k, v in sorted(langs.items(), key=lambda kv: -kv[1])[:8]))
    core = sorted(
        ((len(set(cm.imported_by.get(p, []))), p) for p in files if not is_test(p)),
        reverse=True,
    )
    core = [(n, p) for n, p in core if n > 1][:10]
    if core:
        lines.append("Most imported (the core):")
        for n, p in core:
            doc = files[p].get("doc")
            lines.append(f"  {p} - imported by {n} files" + (f" - {doc}" if doc else ""))
    mains = [p for p, f in files.items() if f.get("main")][:8]
    if mains:
        lines.append("Run as scripts: " + ", ".join(mains))
    skipped = [p for p, f in files.items() if f.get("skipped") or f.get("error")]
    if skipped:
        lines.append(f"Not read ({len(skipped)}): " + ", ".join(skipped[:5]) + (" ..." if len(skipped) > 5 else ""))
    lines.append(ASK)
    return "\n".join(lines)


def folder_view(cm: CodeMap, folder: str) -> str:
    prefix = f"{folder}/" if folder else ""
    inside = sorted(p for p in cm.files if p.startswith(prefix))
    if not inside:
        return f"No files under {folder}/ in the code map."
    direct = [p for p in inside if "/" not in p[len(prefix):]]
    sub = _folders([p[len(prefix):] for p in inside])
    subdirs = sorted(f for f in sub if "/" not in f)
    lines = [f"{folder or 'The project'}/ - {_n(len(inside), 'file')} (as of {_when(cm.data)})"]
    if subdirs:
        lines.append("Folders: " + ", ".join(f"{d}/ ({sub[d]})" for d in subdirs))
    for p in direct[:60]:
        f = cm.files[p]
        bits = [f.get("lang") or ""]
        if f.get("lines"):
            bits.append(f"{f['lines']} lines")
        if f.get("defs"):
            bits.append(_n(len(f["defs"]), "definition"))
        users = set(cm.imported_by.get(p, []))
        if users:
            bits.append(f"imported by {len(users)}")
        doc = f" - {f['doc']}" if f.get("doc") else ""
        lines.append(f"  {p[len(prefix):]} ({', '.join(b for b in bits if b)}){doc}")
    if len(direct) > 60:
        lines.append(f"  ... and {len(direct) - 60} more files")
    lines.append(ASK)
    return "\n".join(lines)


def outline(cm: CodeMap, path: str) -> str:
    f = cm.files[path]
    head = f"{path} - {f.get('lang') or 'file'}" + (f", {f['lines']} lines" if f.get("lines") else "")
    lines = [head]
    if f.get("doc"):
        lines.append(f.get("doc"))
    if f.get("skipped") or f.get("error"):
        lines.append(f"Not read: {f.get('skipped') or f.get('error')}.")
    uses = sorted(set(cm.imports_of.get(path, [])))
    if uses:
        lines.append("Imports: " + ", ".join(uses[:20]) + (f" and {len(uses) - 20} more" if len(uses) > 20 else ""))
    if f.get("lang") == "python":
        own = cm.packages()
        external = sorted({
            spec.split(".", 1)[0] for _k, spec, _n2, _a, _l in f.get("imports") or []
            if spec and not spec.startswith(".") and spec.split(".", 1)[0] not in own
        })
        if external:
            lines.append("Also imports (outside the project): " + ", ".join(external[:20]))
    users = sorted(set(cm.imported_by.get(path, [])))
    if users:
        tests = [u for u in users if is_test(u)]
        lines.append(
            f"Imported by {len(users)}: " + ", ".join([u for u in users if not is_test(u)][:15])
            + (f"; tests: {', '.join(tests[:8])}" if tests else "")
        )
    defs = f.get("defs") or []
    if defs:
        lines.append("Definitions:")
        for d in defs[:_LINES]:
            depth = d["name"].count(".")
            lines.append(_def_line(cm, f"{path}::{d['name']}", "  " + "  " * depth))
        if len(defs) > _LINES:
            lines.append(f"  ... and {len(defs) - _LINES} more")
    elif not f.get("skipped"):
        lines.append("No definitions read from this file (only Python and JavaScript/TypeScript are read).")
    lines.append('who_uses("<name>", depth=2) shows what depends on one of them.')
    return "\n".join(lines)


def symbol_report(cm: CodeMap, query: str) -> str:
    ids = cm.find(query)
    if not ids:
        return (
            f'Nothing named "{query}" in the code map ({_n(len(cm.defs), "definition")}, '
            f"as of {_when(cm.data)}). It may be defined in a file the map does not read "
            "(only Python and JavaScript/TypeScript are), or spelled differently."
        )
    exact = [i for i in ids if i.split("::", 1)[1].rsplit(".", 1)[-1].lower() == query.rsplit(".", 1)[-1].strip("()").lower()]
    lines = [] if exact else [f'No exact match for "{query}"; the closest:']
    for ident in ids[:8]:
        d = cm.defs[ident]
        lines.append(f"{_site(cm, ident)} {d['kind']} {d['name']}{d.get('sig', '')}")
        if d.get("doc"):
            lines.append(f"  {d['doc']}")
        if d.get("decorators"):
            lines.append("  decorated: " + ", ".join("@" + x for x in d["decorators"]))
        users = cm.used_by.get(ident, [])
        if users:
            files: dict[str, int] = {}
            for u in users:
                files[u[0]] = files.get(u[0], 0) + 1
            listed = sorted(files.items(), key=lambda kv: (is_test(kv[0]), -kv[1], kv[0]))
            by_name = " (JS/TS: matched by name)" if any(u[4] == "~" for u in users) else ""
            lines.append(
                f"  used {_n(len(users), 'time')} in {_n(len(files), 'file')}{by_name}: "
                + ", ".join(f"{p} ({n})" for p, n in listed[:8])
                + (" ..." if len(listed) > 8 else "")
            )
        else:
            lines.append("  no uses found in the project")
        calls = cm.uses.get(ident, [])
        targets = []
        for ref in calls:
            t = ref[2]
            if t not in targets and t != ident:
                targets.append(t)
        if targets:
            lines.append("  uses: " + ", ".join(t.split("::", 1)[1] or t.split("::", 1)[0] for t in targets[:12])
                         + (" ..." if len(targets) > 12 else ""))
    if len(ids) > 8:
        lines.append(f"... and {len(ids) - 8} more definitions with that name")
    lines.append(f'who_uses("{query}", depth=2) lists every use, and what uses those.')
    return "\n".join(lines)


def _targets(cm: CodeMap, target: str) -> tuple[list[str], str]:
    """Definition ids (or `path::` for a file) and how they were found."""
    path = cm.file_of(target)
    if path and ("/" in target or "\\" in target or "." in target.rsplit("/", 1)[-1] and os.path.splitext(target)[1].lower() in LISTED_EXT):
        return [f"{path}::"], "file"
    ids = cm.find(target)
    # the name after `path::` in an id, else after the last dot
    want = target.strip().strip("()").split("::", 1)[-1].rsplit(".", 1)[-1].lower()
    exact = [i for i in ids if i.split("::", 1)[1].rsplit(".", 1)[-1].lower() == want]
    if exact:
        if "::" not in target:
            real = [i for i in exact if not is_test(cm.defs[i]["path"])]
            exact = real or exact
        return exact, "name"
    if path:
        return [f"{path}::"], "file"
    return [], "none"


def users_report(cm: CodeMap, target: str, depth: int = 1) -> str:
    depth = max(1, min(int(depth or 1), 4))
    ids, how = _targets(cm, target)
    if not ids:
        return (
            f'Nothing named "{target}" in the code map. find_symbol("{target}") '
            "suggests close names; a file can be given by its path."
        )
    lines: list[str] = []
    if len(ids) > 1:
        lines.append(f'"{target}" names {len(ids)} definitions; each is listed.')
    budget = _LINES
    tests: set[str] = set()
    for ident in ids[:4]:
        path, qual = ident.split("::", 1)
        if how == "file":
            lines.append(f"Who uses {path}:")
            importers = sorted(set(cm.imported_by.get(path, [])))
            lines.append(f"  imported by {_n(len(importers), 'file')}: " + (", ".join(importers[:25]) or "none"))
            tests.update(i for i in importers if is_test(i))
            inner = cm.users_of_file(path)
            ranked = sorted(inner.items(), key=lambda kv: -len({r[0] for r in kv[1]}))
            if ranked:
                lines.append("  its definitions used elsewhere:")
                for t, refs in ranked[:20]:
                    files = sorted({r[0] for r in refs})
                    tests.update(f for f in files if is_test(f))
                    lines.append(f"    {t.split('::', 1)[1]} - {_n(len(refs), 'use')} in {', '.join(files[:6])}" + (" ..." if len(files) > 6 else ""))
            start = [f"{path}::"] + [t for t, _ in ranked]
        else:
            lines.append(f"Who uses {qual} ({_site(cm, ident)}):")
            start = [ident]
        seen: set[str] = set()
        levels: dict[int, dict[str, list[str]]] = {}
        counted: dict[int, int] = {}
        for root_id in start[: 1 if how != "file" else 12]:
            for distance, user, refs in cm.impact(root_id, depth):
                if user in seen:
                    continue
                seen.add(user)
                upath, uscope = user.split("::", 1)
                if is_test(upath):
                    tests.add(upath)
                if how == "file" and distance == 1 and (not uscope or upath == path):
                    continue  # importers are listed above; uses inside the file are not users
                at = " ".join(f"L{r[3]}" for r in refs[:4]) + (" ..." if len(refs) > 4 else "")
                guess = " (by name)" if refs and all(r[4] == "~" for r in refs) else ""
                place = (uscope or "(module level)") + (f" {at}" if at else "") + guess
                levels.setdefault(distance, {}).setdefault(upath, []).append(place)
                counted[distance] = counted.get(distance, 0) + 1
        for distance in sorted(levels):
            by_file = levels[distance]
            head = "Directly" if distance == 1 else f"{distance} steps away (they use the ones above)"
            lines.append(f"  {head} - {_n(counted[distance], 'place')} in {_n(len(by_file), 'file')}:")
            ordered = sorted(by_file.items(), key=lambda kv: (is_test(kv[0]), kv[0]))
            for upath, places in ordered:
                if budget <= 0:
                    rest = len(ordered) - ordered.index((upath, places))
                    lines.append(f"    ... and {_n(rest, 'more file')}; ask about one of them.")
                    break
                shown = "; ".join(places[:6]) + (f"; and {len(places) - 6} more" if len(places) > 6 else "")
                lines.append(f"    {upath}: {shown}")
                budget -= 1
        if not seen and how != "file":
            lines.append("  no uses found in the project")
        d = cm.defs.get(ident)
        if d and d["kind"] == "method":
            exact = {(r[0], r[3]) for r in cm.used_by.get(ident, [])}
            maybe = [c for c in cm.possible_calls(qual.rsplit(".", 1)[-1]) if (c[0], c[2]) not in exact]
            if maybe:
                lines.append(
                    f"  possibly ({len(maybe)} calls .{qual.rsplit('.', 1)[-1]}(...) on an object of unknown type): "
                    + ", ".join(f"{p} {s or '(module)'} L{n}" for p, s, n in maybe[:8]) + (" ..." if len(maybe) > 8 else "")
                )
    if tests:
        lines.append("Tests that reach it: " + ", ".join(sorted(tests)[:15]) + (" ..." if len(tests) > 15 else ""))
    if depth == 1:
        lines.append(f'Before changing it: who_uses("{target}", depth=2) adds what uses those.')
    return "\n".join(lines)


def summary_line(data: dict) -> str:
    """One line on what a map holds (the session brief)."""
    files = data.get("files") or {}
    stats = data.get("stats") or {}
    counts = _folders(list(files))
    tops = sorted(((n, f) for f, n in counts.items() if "/" not in f), key=lambda nf: (-nf[0], nf[1]))
    folders = ", ".join(f"{f}/ ({n})" for n, f in tops[:6])
    return (
        f"{_n(len(files), 'file')}, {_n(int(stats.get('symbols') or 0), 'definition')}, "
        f"{_n(int(stats.get('references') or 0), 'reference')}"
        + (f"; top folders {folders}" if folders else "") + "."
    )


def answer(root: Path, path: str | None = None) -> str:
    """get_project_map: the overview, a folder, or a file's outline."""
    cm = current(root)
    if not path or path.strip() in ("", ".", "/"):
        return overview(cm)
    found = cm.file_of(path)
    if found:
        return outline(cm, found)
    folder = cm.folder_of(path)
    if folder is not None:
        return folder_view(cm, folder)
    return (
        f'No file or folder "{path}" in the code map. Give a path from the '
        "project root (get_project_map() lists the folders), or use "
        f'find_symbol("{path}") for a function or class.'
    )
