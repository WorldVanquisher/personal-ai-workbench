"""pai round web: the round board in the browser, READ-ONLY (prototype for docs/WORKSPACE.md).

    pai round web [ROUND.json] [--port N] [--no-browser]

Shows ROUND.json (lanes, branches, sessions, folders), the live lane state (the same tmux +
/proc + files reading as `pai round status`; no model), the open decisions with their sha, and
the last `pai round collect`. It has no button that changes anything: approving, answering a
decision and publishing stay in the terminal (pai decide answer, pai worktree publish) for this
round of the design (owner decision D5).

Same protections as `pai edit` and `pai worktree web` (swarm/mdserver/server.py): 127.0.0.1
only, a one-time sign-in link, an HttpOnly SameSite=Strict session cookie, Host and Origin
checks, a strict Content-Security-Policy. On top of that, this server answers only its own
pages and GET routes: every POST except /login and /logout, every PUT/PATCH/DELETE and every other path
(the editor's /api/file, /api/save, ...) is refused, even with a valid session and CSRF header.
"""
import http.server
import os
import secrets
import signal
import sys
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
MD_DIR = os.path.join(HERE, "mdserver")
for d in (HERE, MD_DIR):
    if d not in sys.path:
        sys.path.insert(0, d)
import round as rnd  # noqa: E402
import round_board  # noqa: E402
import round_budget  # noqa: E402
import round_pause  # noqa: E402
import round_collect  # noqa: E402
import round_status  # noqa: E402
import round_wait  # noqa: E402
import server  # noqa: E402

STATIC = {"/static/round.js": ("round.js", "text/javascript; charset=utf-8"),
          "/static/round.css": ("round.css", "text/css; charset=utf-8"),
          "/static/app.css": ("app.css", "text/css; charset=utf-8")}
OPEN_GET = {"/", "/open", "/healthz", "/api/session"}
SAFE_ROUND_FIELDS = ("round", "project", "github", "base_branch", "base_sha", "base_source", "vault_source", "trusted_root",
                     "tmux_session", "created", "status", "closed")


def pause_of(r):
    """What the page shows of a pause, or None while the round is not paused."""
    rec = round_pause.record(r)
    if not rec:
        return None
    return {"paused_at": rec.get("paused_at"), "mode": rec.get("mode"),
            "resume_order": ["%s %s" % (s.get("action"), s.get("lane")) for s in rec.get("resume_plan") or []]}


TEXT_CUT = 1000  # characters of a text that came from a file (claude's words, a refusal): the page is not a log viewer
REFUSE_KINDS = ("guard", "permission", "classifier", "builtin")


def _n(x, default=0):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and abs(x) != float("inf") else default


def _t(x):
    return x[:TEXT_CUT] if isinstance(x, str) else None


def clean_lane(ln):
    """The lane with a `headless` summary and `events` of the shape the readers expect: whatever else a damaged or old
    ROUND.json holds there is dropped, so one bad record costs its own fields, not the page."""
    ln = dict(ln)
    h = ln.get("headless")
    if isinstance(h, dict):
        ln["headless"] = dict(h, runs=int(_n(h.get("runs"))), usd=float(_n(h.get("usd"))),
                              unknown_cost_runs=int(_n(h.get("unknown_cost_runs"))),
                              last_exit=h["last_exit"] if isinstance(h.get("last_exit"), int) and not isinstance(h["last_exit"], bool) else None)
    else:
        ln["headless"] = {}
    ev = ln.get("events")
    ln["events"] = [e for e in ev if isinstance(e, dict)] if isinstance(ev, list) else []
    return ln


def last_run_of(ln):
    """What the page shows of the lane's newest headless event (round_wait.last_run), or None."""
    ev = round_wait.last_run(ln)
    if ev is None:
        return None
    reason = ev.get("reason") if isinstance(ev.get("reason"), dict) else None
    ref = ev.get("refused") if isinstance(ev.get("refused"), dict) else None
    refused = None
    if ref is not None:
        first = ref.get("first")
        refused = dict({k: int(_n(ref.get(k))) for k in REFUSE_KINDS},
                       first=[_t(x) for x in first[:3] if isinstance(x, str)] if isinstance(first, list) else [])
    return {"at": _t(ev.get("at")), "exit": ev["exit"] if isinstance(ev.get("exit"), int) and not isinstance(ev["exit"], bool) else None,
            "stopped": _t(ev.get("stopped")), "subtype": _t(ev.get("subtype")),
            "cost_usd": ev["cost_usd"] if _n(ev.get("cost_usd"), None) is not None else None,
            "failed": bool(ev.get("failed")),
            "reason": {"text": _t(reason.get("text")), "login": reason.get("login") is True} if reason and (reason.get("text") or reason.get("login")) else None,
            "refused": refused, "refused_total": sum(refused[k] for k in REFUSE_KINDS) if refused else 0}


def headless_of(ln, row):
    """The lane's headless run for the page, from the row `pai round status` made (round_status.lane_status) and the
    record `pai round wait` reads (round_wait.last_run); None for a lane that never ran headless."""
    h = row.get("headless")
    if not h:
        return None
    beat = h.get("beat")
    if beat:
        beat = dict(beat, text=round_status.beat_text(beat))
    done = bool(ln.get("handoff_dir")) and os.path.isfile(os.path.join(ln["handoff_dir"], "DONE"))
    return {"running": bool(h.get("running")), "runs": h["runs"], "usd": h["usd"], "unknown_cost_runs": h["unknown_cost_runs"],
            "last_exit": h["last_exit"], "line": round_status.headless_flag(h), "beat": beat, "last": last_run_of(ln),
            "done": done, "hl": round_wait.hl_state(ln)["state"], "quiet_problem": _t(row.get("quiet_problem")) if h.get("running") else None}


def shown_state(row, h):
    """(text, class) the page shows as a lane's state. The one place that rule lives: a lane with a headless record has no
    tmux window by design, so `no-window` is not a fault there and is shown as `headless: running` / `headless: ended`
    (neutral); a lane that should have a window and has none, and every other state, is shown as `pai round status` says.
    The status row itself (its `state`) is not changed."""
    state = row.get("state")
    if state == "no-window" and row.get("headless"):
        running = bool((h or {}).get("running"))
        return ("headless: running" if running else "headless: ended"), ("headless-running" if running else "headless-ended")
    return state, ("state-%s" % state if state else "")


def headless_total(r, cfg):
    """One line for the whole round: what the round cost the way `pai round budget` and the budget line count it
    (round_collect.round_total: headless runs, rc runs and jev), what part of it the headless runs are, and the
    `[budget] pause_at_usd` line; None without a headless run."""
    lanes = r["lanes"]
    hs = [ln["headless"] for ln in lanes if ln.get("headless")]
    if not hs:
        return None
    line, problem = None, None
    try:
        line, problem = round_collect.pause_line(cfg or {})
    except Exception as e:  # noqa: BLE001  the page must not fail on its configuration
        problem = "budget not read: %s" % e
    hl_usd = round(sum(max(h["usd"], 0) for h in hs), 6)
    usd, unknown = hl_usd, sum(max(h["unknown_cost_runs"], 0) for h in hs)
    try:
        usd, unknown = round_collect.round_total(r, cfg or {})
    except Exception as e:  # noqa: BLE001
        problem = "; ".join(x for x in (problem, "round total not read, the headless part is shown: %s" % e) if x)
    return {"usd": usd, "headless_usd": hl_usd, "unknown_cost_runs": unknown, "runs": sum(max(h["runs"], 0) for h in hs),
            "running": 0, "pause_at_usd": line, "pause_problem": _t(problem), "over": line is not None and usd >= line}


def quota_text_of(r):
    """The usage-limit line `pai round status` prints (round_budget.quota_line, the one function), or None without a reading;
    a reading that cannot be read costs this line, not the page."""
    try:
        q = round_budget.quota_latest(r)
        return round_budget.quota_line(q) if q else None
    except Exception:  # noqa: BLE001
        return None


class Board:
    def __init__(self, round_file, tmux=None, cfg=None):
        self.round_file = round_file
        self.tmux = tmux
        self.cfg = cfg

    def config(self):
        if self.cfg is not None:
            return self.cfg
        try:
            return rnd.load_config()[0] or {}
        except Exception:  # noqa: BLE001  a status must not fail on its configuration (round_status does the same)
            return {}

    def load(self):
        try:
            return rnd.load_round(self.round_file)
        except rnd.RoundError as e:
            raise server.Refused(404, str(e))

    def board(self, q, sid):
        r = self.load()
        dec = round_board.open_decisions(r)
        collect = None
        p = os.path.join(r["state_dir"], "COLLECT.json")
        if os.path.isfile(p):
            import json
            with open(p, encoding="utf-8") as f:
                try:
                    collect = json.load(f)
                except ValueError:
                    collect = {"error": "COLLECT.json is not JSON"}
        lanes = [{k: ln.get(k) for k in ("name", "branch", "session_name", "tmux_target", "worktree", "handoff_dir",
                                         "prompt_sha256")} for ln in r["lanes"]]
        return {"round": {k: r.get(k) for k in SAFE_ROUND_FIELDS}, "lanes": lanes,
                "decisions": [{"id": d["id"], "title": d["title"], "text": d["text"], "sha": d["sha"][:12],
                               "fields": d["fields"], "sheet": os.path.relpath(d["sheet"], r["vault"])} for d in dec],
                "collect": collect, "pause": pause_of(r), "read_only": True}

    def status(self, q, sid):
        r = self.load()
        r = dict(r, lanes=[clean_lane(ln) for ln in r["lanes"]])
        cfg = self.config()
        rows = round_status.status(r, tmux=self.tmux, cfg=cfg)
        keep = ("lane", "state", "why", "dialog", "draft_chars", "window", "target", "worktree", "agent_name", "name_ok", "queue")
        by = {ln["name"]: ln for ln in r["lanes"]}
        out = []
        for x in rows:
            d = dict({k: x.get(k) for k in keep}, checkpoint=(x.get("checkpoint") or {}).get("name"),
                     restart=bool((x.get("checkpoint") or {}).get("restart")))
            try:
                d["headless"] = headless_of(by[x["lane"]], x)
            except Exception as e:  # noqa: BLE001  one lane's bad record costs that lane's headless part only
                d["headless"] = {"error": "%s: %s" % (type(e).__name__, _t(str(e)))}
            d["shown_state"], d["shown_class"] = shown_state(x, d["headless"])
            out.append(d)
        total = headless_total(r, cfg)
        if total:
            total["running"] = sum(1 for d in out if (d["headless"] or {}).get("running"))
        return {"pause": pause_of(r), "lanes": out, "headless": total, "quota_text": quota_text_of(r)}


def make_handler(app, board):
    Base = server.make_handler(app)
    import rules_web
    routes = {"/api/round/board": board.board, "/api/round/status": board.status,
              # R7-INB-010: the same pending list as the decision page, read here only (counts and ids)
              "/api/round/decisions": lambda q, sid: rules_web.round_decisions(board.load())}

    class ReadOnly(Base):
        def do_GET(self):
            if not self.host_ok():
                return self.send(403, {"error": "unexpected Host or Origin"})
            path = urllib.parse.urlsplit(self.path).path
            if path in STATIC:
                fn, ctype = STATIC[path]
                with open(os.path.join(MD_DIR, "static", fn), "rb") as f:
                    return self.send(200, f.read(), ctype)
            if path in routes:
                sid = self.session()
                if not sid:
                    return self.send(401, {"error": "log in first"})
                try:
                    return self.send(200, routes[path](urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query), sid))
                except server.Refused as e:
                    return self.send(e.code, {"error": str(e)})
                except Exception as e:  # noqa: BLE001
                    return self.send(500, {"error": "%s: %s" % (type(e).__name__, e)})
            if path not in OPEN_GET:
                return self.send(404, {"error": "not found (this board is read-only)"})
            return Base.do_GET(self)

        def do_POST(self):
            if not self.host_ok():
                return self.send(403, {"error": "unexpected Host or Origin"})
            if urllib.parse.urlsplit(self.path).path in ("/login", "/logout"):  # signing in or out writes no data
                return Base.do_POST(self)
            return self.send(405, {"error": "this board is read-only"}, extra=(("Allow", "GET"),))

        def _refuse(self):
            return self.send(405, {"error": "this board is read-only"}, extra=(("Allow", "GET"),))

        do_PUT = do_PATCH = do_DELETE = _refuse

    return ReadOnly


def serve(round_file, port=0, token=None, tmux=None, cfg=None):
    cfg = {"roots": [], "port": port, "one_time_token": True}
    app = server.App(cfg, token or secrets.token_urlsafe(24))
    app.pages = {"/": "round.html"}
    httpd = server.Server(("127.0.0.1", port), make_handler(app, Board(round_file, tmux, cfg)))
    if port == 0:
        app.port = httpd.server_address[1]
        app.hosts |= {"127.0.0.1:%d" % app.port, "localhost:%d" % app.port}
    return httpd, app


def main(round_file, port=0, no_browser=False, out=None, opener=None):
    out = out or sys.stdout
    rnd.load_round(round_file)  # refuse early when it cannot be read
    if port and not 1024 <= port <= 65535:
        raise rnd.RoundError("--port must be between 1024 and 65535")
    token = secrets.token_urlsafe(24)
    try:
        httpd, app = serve(round_file, port, token)
    except OSError as e:
        print("pai round web: cannot listen on 127.0.0.1:%s (%s)" % (port or "any", e.strerror or e), file=sys.stderr)
        return 1
    url = "http://127.0.0.1:%d/open?t=%s" % (httpd.server_address[1], token)
    print("pai round web (EXPERIMENTAL, read-only): %s" % round_file, file=out)
    print("  open:  %s" % url, file=out)
    print("  The link signs in once. Nothing on the page changes anything; answer decisions with pai decide answer.", file=out)
    print("  From another computer: ssh -N -L %d:127.0.0.1:%d YOU@THIS-HOST, then open the link there."
          % (httpd.server_address[1], httpd.server_address[1]), file=out)
    out.flush()
    if not no_browser:
        import edit
        edit.open_browser(url, opener)

    def stop(*_):
        raise KeyboardInterrupt

    for name in ("SIGINT", "SIGTERM"):
        signal.signal(getattr(signal, name), stop)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    print("\npai round web: stopped. Nothing was changed.", file=out)
    return 0
