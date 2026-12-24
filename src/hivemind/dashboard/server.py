"""The dashboard's local web server: 127.0.0.1 only.

It answers GET and HEAD for `/` and `/p/<id>`, in one of two views (the
developer view or the simple view, see view_of), and POST for
`/api/p/<id>/<action>`: the changes a project's page lets a person make
(actions.py), and what the page reads that way: the review and the git
history. `/api/scratch/<session id>/move` is the main page's one change:
a scratch session moved into a project. Any other method gets 501 from the
standard library. Every request re-reads the projects, so Refresh shows the
latest; nothing is written to disk except what a person changes on a page.

Requests must name the server by its local address. A page on another site
can point its own domain name at 127.0.0.1 ("DNS rebinding") and read the
answers as if they were its own; such requests arrive with that site's name
in the Host header, and get nothing.

A change must come from a dashboard page itself, so that no other website
open in the same browser can make one ("cross-site request forgery"):

- it carries the secret this run of the server put in its pages, in a
  header of its own. Another site cannot read a dashboard page to learn it,
  and a browser does not let a page on another site set that header here
  without asking first, which this server refuses;
- its Origin header names this server, and the browser's Sec-Fetch-Site,
  when sent, says same-origin;
- its body is JSON, at most MAX_BODY bytes.
"""
from __future__ import annotations

import json
import re
import secrets
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

from hivemind.dashboard import actions, data, pages

# One project's page: /p/ and its registry id, percent-encoded (data.project_href).
_PROJECT_PATH = re.compile(r"^/p/([^/]{1,512})$")
# A change to one project: /api/p/<id>/<action>.
_API_PATH = re.compile(r"^/api/p/([^/]{1,512})/([a-z]{1,20})$")
# A change to one scratch session: /api/scratch/<session id>/<action>.
_SCRATCH_API_PATH = re.compile(r"^/api/scratch/([A-Za-z0-9_-]{1,128})/([a-z]{1,20})$")
_LOCAL_NAMES = ("127.0.0.1", "localhost")
TOKEN_HEADER = "X-HiveMind-Token"
MAX_BODY = 64 * 1024


def host_is_local(host: str | None) -> bool:
    """True when a Host header names this machine's loopback address."""
    if not host:
        return False
    name = host.strip().lower()
    if name.count(":") == 1:
        name, _, port = name.partition(":")
        if not port.isdigit():
            return False
    return name in _LOCAL_NAMES


def _project_id(segment: str) -> str | None:
    """The registry id a `/p/<id>` address names, or None when it is not
    valid percent-encoded UTF-8."""
    try:
        return unquote(segment, errors="strict")
    except UnicodeDecodeError:
        return None


def view_of(target: str, cookie: str | None, default: str = "developer") -> str:
    """Which view of a page a request asks for: `?view=simple` or
    `?view=developer` in its address, else the view the person last switched
    to (the pages keep it in the hm-view cookie), else `default`."""
    asked = parse_qs(urlsplit(target).query).get("view", [])
    if asked and asked[-1] in pages.VIEWS:
        return asked[-1]
    if cookie:
        jar = SimpleCookie()
        try:
            jar.load(cookie)
        except CookieError:
            return default
        kept = jar.get(pages.VIEW_COOKIE)
        if kept is not None and kept.value in pages.VIEWS:
            return kept.value
    return default


def global_html(nonce: str | None = None, write: str | None = None,
                view: str = "developer") -> tuple[str, int]:
    """The list of every registered project, read now, and how many it shows.
    `write` is the secret the page's one change (moving scratch memory into a
    project) carries."""
    payload = data.global_payload()
    if write:
        payload["write"] = write
    return pages.global_page(payload, nonce or pages.new_nonce(), view), len(payload["projects"])


def make_server(port: int = 8787, view: str = "developer") -> ThreadingHTTPServer:
    """A local HTTP server for the dashboard, bound to 127.0.0.1 only.

    Port 0 picks a free port (tests). The server's `token` is the secret its
    pages send with a change; it is new every time the server starts. `view`
    is what a browser gets before anyone switches views on a page."""
    token = secrets.token_urlsafe(32)
    default_view = view if view in pages.VIEWS else "developer"

    class Handler(BaseHTTPRequestHandler):
        server_version = "HiveMind"
        sys_version = ""

        def log_message(self, *args):  # keep the terminal quiet
            pass

        def _headers(self, code: int, kind: str, length: int, policy: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-store")  # always fresh
            self.send_header("Content-Security-Policy", policy)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.end_headers()

        def _send(self, code: int, html: str, nonce: str) -> None:
            body = html.encode("utf-8")
            self._headers(code, "text/html; charset=utf-8", len(body), pages.content_security_policy(nonce))
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, code: int, payload: dict) -> None:
            body = json.dumps(payload).encode("utf-8")
            self._headers(code, "application/json; charset=utf-8", len(body),
                          "default-src 'none'; frame-ancestors 'none'")
            self.wfile.write(body)

        def do_GET(self):
            nonce = pages.new_nonce()
            if not host_is_local(self.headers.get("Host")):
                self._send(403, pages.message_page(
                    "Open the dashboard from this computer.",
                    "It answers only at 127.0.0.1 or localhost.", nonce), nonce)
                return
            path = urlsplit(self.path).path
            view = view_of(self.path, self.headers.get("Cookie"), default_view)
            if path in ("/", "/index.html"):
                html, _ = global_html(nonce, token, view)  # every project re-read, live
                self._send(200, html, nonce)
                return
            match = _PROJECT_PATH.match(path)
            project_id = _project_id(match.group(1)) if match else None
            if project_id is not None:
                try:
                    payload = data.project_payload(project_id)
                except Exception as error:  # noqa: BLE001 - say so on the page
                    self._send(500, pages.message_page(
                        "This project's memory could not be read.", str(error)[:500], nonce), nonce)
                    return
                if payload is not None:
                    payload["write"] = token  # what the page's changes carry
                    self._send(200, pages.project_page(payload, nonce, view), nonce)
                    return
            self._send(404, pages.message_page(
                "Nothing here.", "That project is not registered any more, or the address is wrong.", nonce), nonce)

        do_HEAD = do_GET

        def _refusal(self) -> tuple[int, str] | None:
            """Why this POST is refused, or None when it came from a dashboard page."""
            if not host_is_local(self.headers.get("Host")):
                return 403, "Open the dashboard from this computer."
            port = self.server.server_address[1]
            if self.headers.get("Origin") not in (f"http://127.0.0.1:{port}", f"http://localhost:{port}"):
                return 403, "Changes are made only from the dashboard's own pages."
            if self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
                return 403, "Changes are made only from the dashboard's own pages."
            if not secrets.compare_digest(self.headers.get(TOKEN_HEADER, ""), token):
                return 403, "This page is from an earlier run of hm dashboard. Reload it, then try again."
            if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
                return 415, "Send JSON."
            return None

        def do_POST(self):
            refused = self._refusal()
            if refused:
                self._json(refused[0], {"ok": False, "error": refused[1]})
                return
            path = urlsplit(self.path).path
            match = _API_PATH.match(path)
            scratch_match = None if match else _SCRATCH_API_PATH.match(path)
            project_id = _project_id(match.group(1)) if match else None
            if project_id is None and scratch_match is None:
                self._json(404, {"ok": False, "error": "Nothing here."})
                return
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                self._json(411, {"ok": False, "error": "Say how long the request is."})
                return
            if length < 0 or length > MAX_BODY:
                self._json(413, {"ok": False, "error": "That request is too large."})
                return
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, UnicodeDecodeError):
                body = None
            if not isinstance(body, dict):
                self._json(400, {"ok": False, "error": "Send one JSON object."})
                return
            if scratch_match is not None:
                self._scratch_change(*scratch_match.groups(), body)
                return
            record = next((r for r in data.shown_projects() if r.id == project_id), None)
            if record is None:
                self._json(404, {"ok": False, "error": "That project is not registered any more."})
                return
            action = match.group(2)
            try:
                result = actions.run(record.path, action, body)
            except actions.ActionError as error:
                self._json(error.status, {"ok": False, "error": str(error)})
                return
            except Exception as error:  # noqa: BLE001 - the page shows it
                self._json(500, {"ok": False, "error": f"Not done: {str(error)[:300]}"})
                return
            if action not in actions.READS:  # a line in the terminal for every change
                try:
                    print(f"  {record.path.name}: {result['message']}", flush=True)
                except (OSError, UnicodeError):
                    pass
            self._json(200, result)

        def _scratch_change(self, session_id: str, action: str, body: dict) -> None:
            try:
                result = actions.run_scratch(session_id, action, body)
            except actions.ActionError as error:
                self._json(error.status, {"ok": False, "error": str(error)})
                return
            except Exception as error:  # noqa: BLE001 - the page shows it
                self._json(500, {"ok": False, "error": f"Not done: {str(error)[:300]}"})
                return
            try:
                print(f"  scratch: {result['message']}", flush=True)
            except (OSError, UnicodeError):
                pass
            self._json(200, result)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True  # in-flight renders never block shutdown
    server.token = token
    return server
