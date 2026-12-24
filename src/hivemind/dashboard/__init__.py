"""The local dashboard: every registered project in one page, read live.

`hm dashboard` (commands/dashboard.py) serves two kinds of page from
127.0.0.1 until Ctrl+C:

- `/` lists every registered project, with a preview of the selected one.
- `/p/<id>` is one project's own view: overview, timeline, issues,
  decisions and notes, files, map and plan. `<id>` is the project's id in
  the registry, so the address stays the same when other projects come and go.

`data` reads each project's `.hivemind/` into plain dicts, `pages` turns them
into HTML using the files in `assets/`, and `server` answers the requests.

Design invariants:

- GLOBAL VIEW, NOT GLOBAL STORE. Pages are built from each project's own
  folder on every request. Nothing is copied into a central place and nothing
  is written to disk: a fixed folder holding every client's memory would be
  readable by any agent session.
- Read only. The server answers GET and HEAD and nothing else, so no other
  website can change memory through it.
- Nothing leaves the machine. Pages load no fonts, scripts or images from the
  network, and the Content-Security-Policy header makes the browser refuse
  any that slip in.
- Memory text is untrusted: repo content, git messages and AI agents write
  it. It reaches the page as escaped JSON and is escaped again before it
  touches the DOM.
"""
