"""The dashboard's HTML, put together from the files in `assets/`.

Each page is one self-contained response: the stylesheet, the scripts, the
logo, the favicon (a data: address) and the data are inlined, so the browser
never asks for anything else, not even /favicon.ico. Slots in a
template are filled in a single pass, so memory text that happens to contain
`{{DATA}}` or `{{CSS}}` is never filled in a second time.
"""
from __future__ import annotations

import base64
import html
import json
import re
import secrets
from functools import lru_cache
from importlib import resources
from typing import Any

from hivemind import __version__

_SLOT = re.compile(r"\{\{([A-Z_]+)\}\}")


def json_for_script(value: Any) -> str:
    """JSON for embedding inside an HTML <script> tag.

    `json.dumps` leaves `<` and `>` untouched, so any event text containing
    `</script>` closes the tag early — the rest of the payload is then parsed
    as HTML and the whole page dies with a SyntaxError. Escaping `<`, `>`
    and `&` as \\uXXXX keeps the value a valid JS string while making a tag
    breakout impossible. U+2028/U+2029 are legal in JSON but not in JS source.
    """
    return (
        json.dumps(value)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace(" ", "\\u2028")
        .replace(" ", "\\u2029")
    )


@lru_cache(maxsize=None)
def asset(name: str) -> str:
    """One file from assets/ (`simple/...` for the simple view's), as text.
    Read once per process."""
    node = resources.files("hivemind.dashboard") / "assets"
    for part in name.split("/"):
        node = node / part
    return node.read_text(encoding="utf-8")


@lru_cache(maxsize=None)
def favicon_href() -> str:
    """The tab icon as a data: address, which the policy's `img-src data:`
    allows: the browser shows it without asking the server for a file."""
    svg = asset("favicon.svg").strip().encode("utf-8")
    return "data:image/svg+xml;base64," + base64.b64encode(svg).decode("ascii")


def _brand() -> dict[str, str]:
    """The slots every page shares: the header's logo and the tab icon."""
    return {"LOGO": asset("logo.svg").strip(), "FAVICON": favicon_href()}


def new_nonce() -> str:
    """A fresh token for one response: only scripts carrying it may run."""
    return secrets.token_urlsafe(18)


def content_security_policy(nonce: str) -> str:
    """What the browser may load for a page: nothing from anywhere else.

    Only the page's own inline scripts run (they carry the nonce), styles are
    inline, and fonts, images, frames and form posts are refused. Requests may
    go only to this same server (`connect-src 'self'`), which is how a
    project's page sends a change; even text that slipped past escaping could
    not fetch from or send to any other address.
    """
    return (
        "default-src 'none'; "
        f"script-src 'nonce-{nonce}'; "
        "style-src 'unsafe-inline'; "
        "img-src data:; "
        "connect-src 'self'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    )


def _fill(template: str, slots: dict[str, str]) -> str:
    return _SLOT.sub(lambda m: slots.get(m.group(1), m.group(0)), template)


# ── two views of the same pages ─────────────────────────────────────────
#
# The developer view (index.html, project.html) is dense and keyboard-led.
# The simple view (assets/simple/) shows the same memory in plain words for
# people who only read and tidy it. Both get the same DATA. Which one a
# request gets is server.view_of: `?view=` in the address, else the
# VIEW_COOKIE the pages set when someone switches, else the server's default.

VIEWS = ("developer", "simple")
VIEW_COOKIE = "hm-view"

# Every page runs this first: `?view=simple` or `?view=developer` in the
# address is remembered in the cookie (so the next page opens the same way),
# and the address is left without it.
VIEW_SYNC_JS = (
    "try{var q=new URLSearchParams(location.search),v=q.get('view');"
    "if(v==='simple'||v==='developer'){document.cookie='" + VIEW_COOKIE + "='+v+';path=/;max-age=31536000;samesite=strict';"
    "q.delete('view');var s=q.toString();history.replaceState(null,'',location.pathname+(s?'?'+s:'')+location.hash);}}"
    "catch(e){}"
)

# The simple view's files, in the order they are put together. Every page
# gets util.js (the escaper and other helpers) first.
SIMPLE_HOME_CSS = ("simple/base.css", "simple/home.css")
SIMPLE_HOME_JS = ("util.js", "simple/core.js", "simple/home.js")
SIMPLE_SECTIONS = ("overview", "decisions", "problems", "plan", "history", "files", "code", "tidy")
SIMPLE_PROJECT_CSS = ("simple/base.css", "simple/project.css",
                      *(f"simple/{name}.css" for name in SIMPLE_SECTIONS))
# simple/project.js comes last: it starts the page once every section has
# registered itself with UI.section().
SIMPLE_PROJECT_JS = ("util.js", "markdown.js", "simple/core.js",
                     *(f"simple/{name}.js" for name in SIMPLE_SECTIONS), "simple/project.js")


def simple_assets() -> tuple[str, ...]:
    """Every file the simple view is made of, each once."""
    names = (*SIMPLE_HOME_CSS, *SIMPLE_HOME_JS, *SIMPLE_PROJECT_CSS, *SIMPLE_PROJECT_JS, "simple/page.html")
    return tuple(dict.fromkeys(names))


def _page(template: str, script: str, payload: dict, nonce: str, title: str = "") -> str:
    page_js = asset(script)
    if script == "project.js":
        page_js = asset("markdown.js") + "\n" + page_js
    return _fill(asset(template), {
        **_brand(),
        "NONCE": nonce,
        "VIEW_JS": VIEW_SYNC_JS,
        "CSS": asset("dashboard.css"),
        "COMMON_JS": asset("util.js") + "\n" + asset("common.js"),
        "PAGE_JS": page_js,
        "DATA": json_for_script(payload),
        "VERSION": html.escape(__version__),
        "TITLE": html.escape(title),
    })


def _simple_page(kind: str, css: tuple[str, ...], scripts: tuple[str, ...], payload: dict,
                 nonce: str, title: str) -> str:
    # Each file runs in a script of its own: a mistake in one part stops only
    # that part. A section that fails never registers, and simple/project.js,
    # last, draws every section that did. The sourceURL comment names the file
    # in error messages; it loads nothing.
    return _fill(asset("simple/page.html"), {
        **_brand(),
        "NONCE": nonce,
        "VIEW_JS": VIEW_SYNC_JS,
        "PAGE": kind,
        "CSS": "\n".join(asset(name) for name in css),
        "SCRIPTS": "\n".join(f'<script nonce="{nonce}">\n{asset(name)}\n//# sourceURL={name}\n</script>'
                             for name in scripts),
        "DATA": json_for_script(payload),
        "VERSION": html.escape(__version__),
        "TITLE": html.escape(title),
    })


def global_page(payload: dict, nonce: str, view: str = "developer") -> str:
    """The list of every registered project."""
    if view == "simple":
        return _simple_page("home", SIMPLE_HOME_CSS, SIMPLE_HOME_JS, payload, nonce,
                            "Claude\u2019s memory \u00b7 HiveMind")
    return _page("index.html", "index.js", payload, nonce)


def project_page(payload: dict, nonce: str, view: str = "developer") -> str:
    """One project's own page."""
    name = str(payload.get("name", ""))
    if view == "simple":
        return _simple_page("project", SIMPLE_PROJECT_CSS, SIMPLE_PROJECT_JS, payload, nonce,
                            f"{name} · HiveMind")
    return _page("project.html", "project.js", payload, nonce, title=name)


def message_page(title: str, detail: str, nonce: str) -> str:
    """A short page for a missing project or one whose memory cannot be read."""
    return _fill(asset("message.html"), {
        **_brand(),
        "NONCE": nonce,
        "CSS": asset("dashboard.css"),
        "TITLE": html.escape(title),
        "DETAIL": html.escape(detail),
    })
