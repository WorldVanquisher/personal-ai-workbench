"""The rules page on `pai worktree web` (R7-INB-001; B3-RULES-VIEW.md §4, B4-PROPOSAL-INBOX.md §4/§6).

    GET  /rules                    the page (swarm/mdserver/static/rules.html)
    GET  /api/rules/effective      ?wt=PATH[&agent=claude|codex]: rules_view.effective_rules (the rules lane's data)
    GET  /api/rules/inbox          [?round=ROUND]: agents_inbox.inbox, the round's AGENTS proposals

wtweb.WorktreeWeb.install calls install(app, web) once (one line, a hot file: C2 §2). The routes use
the server's sign-in, session cookie, CSRF header on every POST and Host/Origin checks unchanged
(swarm/mdserver/server.py); a worktree is accepted only if `web.worktree()` lists it.

Which round: ROUND.json from $PAI_ROUND (a file or a round folder) or, with $VAULT, the newest open
round under <vault>/Agent Inbox (swarm/round.py find_round). `?round=NAME` picks another round folder
next to it; the name is a folder name, never a path.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MD_DIR = os.path.join(HERE, "mdserver")
for _d in (HERE, MD_DIR):
    if _d not in sys.path:
        sys.path.insert(0, _d)
import agents_inbox  # noqa: E402
import rules_view  # noqa: E402
import server  # noqa: E402

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
AGENTS = ("claude", "codex")
STATIC = {"/static/rules.js": ("rules.js", "text/javascript; charset=utf-8"),
          "/static/rules.css": ("rules.css", "text/css; charset=utf-8")}


class RulesWeb:
    def __init__(self, web, round_file=None):
        self.web = web
        self.round_file = round_file

    # -- the round ------------------------------------------------------------------------
    def round_path(self, q=None):
        """ROUND.json of the round asked for, or None when no round is configured."""
        import round as rnd
        name = ((q or {}).get("round") or [""])[0]
        try:
            default = rnd.find_round(self.round_file)
        except rnd.RoundError:
            default = None
        if not name:
            return default
        if not NAME.match(name):
            raise server.Refused(400, "round is a round folder name like R7-20261123")
        if default:
            inbox = os.path.dirname(os.path.dirname(os.path.abspath(default)))
        elif os.environ.get("VAULT"):
            inbox = os.path.join(os.path.expanduser(os.environ["VAULT"]), rnd.INBOX)
        else:
            raise server.Refused(404, "no round configured: start pai worktree web with PAI_ROUND or VAULT set")
        return os.path.join(inbox, name, "ROUND.json")

    def round(self, q=None, required=False):
        import round as rnd
        path = self.round_path(q)
        if not path:
            if required:
                raise server.Refused(404, "no round configured: start pai worktree web with PAI_ROUND=<ROUND.json> "
                                          "or VAULT=<vault> set")
            return None
        try:
            return rnd.load_round(path)
        except rnd.RoundError as e:
            raise server.Refused(404, str(e))

    @staticmethod
    def lane_of(r, worktree):
        want = os.path.realpath(worktree)
        for ln in (r or {}).get("lanes") or []:
            if ln.get("worktree") and os.path.realpath(ln["worktree"]) == want:
                return ln
        return None

    # -- GET /api/rules/effective -------------------------------------------------------------
    def effective(self, q, sid):
        w, _ = self.web.worktree(q.get("wt", [""])[0])
        r = self.round(q)
        ln = self.lane_of(r, w["path"])
        agent = q.get("agent", [""])[0] or ((ln or {}).get("def") or {}).get("agent") or "claude"
        if agent not in AGENTS:
            raise server.Refused(400, "agent is claude or codex")
        doc = rules_view.effective_rules(w["path"], agent, round_rec=r if ln else None)
        doc.setdefault("lane", (ln or {}).get("name"))
        if r and ln:
            counts = agents_inbox.inbox(r["state_dir"]).get("counts") or {}
            doc["proposals"] = {"open": counts.get("sealed", 0), "href": "/api/rules/inbox?round=%s" % r["round"]}
        return doc

    # -- GET /api/rules/inbox ------------------------------------------------------------------
    def inbox(self, q, sid):
        r = self.round(q, required=True)
        doc = agents_inbox.inbox(r["state_dir"])
        doc["round"] = r["round"]
        return doc


def install(app, web):
    """Register the rules page and its routes on the `pai worktree web` app. Returns the RulesWeb."""
    rw = RulesWeb(web)
    server.STATIC.update(STATIC)  # the page's own script and style, served like the editor's
    app.pages = dict(app.pages, **{"/rules": "rules.html"})
    app.get_routes.update({"/api/rules/effective": rw.effective, "/api/rules/inbox": rw.inbox})
    return rw
