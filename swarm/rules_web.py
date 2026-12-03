"""The rules page on `pai worktree web` (R7-INB-001; B3-RULES-VIEW.md §4, B4-PROPOSAL-INBOX.md §4/§6).

    GET  /rules                    the page (swarm/mdserver/static/rules.html)
    GET  /api/rules/effective      ?wt=PATH[&agent=claude|codex]: rules_view.effective_rules (the rules lane's data)
    GET  /api/rules/inbox          [?round=ROUND]: agents_inbox.inbox, the round's AGENTS proposals
    GET  /api/round/decisions      [?round=ROUND]: everything the owner has to decide in the round, on one list (AC-3):
                                   open decision sheet items (pai decide list --open), sealed handoffs not decided
                                   (pai handoff list), sealed AGENTS proposals not decided (pai agents inbox)
    POST /api/rules/decide         {id, file, expect_sha, action, reason?, patch?, answer?}: decide_proposal(via=web);
                                   with answer {sheet, sha} the proposal's decision sheet item is answered too
    POST /api/round/handoff        {dir, expect_sha, action, reason?}: pai handoff approve / reject
    POST /api/round/answer         {sheet, id, sha, choice, note?}: pai decide answer --write
    GET  /api/round/boss           the boss view: one row per lane, done / can I accept / what do I do (R7-INB-027)
    GET  /api/round/ledger         every decision with its evidence, approved sha, who decided, and the default (R7-INB-030)
    GET  /api/round/notes          [?dir=lane/cp]: the developer notes on handoffs (docs/REVIEW-NOTES.md)
    POST /api/round/note           {dir, expect_sha, text, target_ref?}: write one note (a new file; the handoff is not touched)

wtweb.WorktreeWeb.install calls install(app, web) once (one line, a hot file: C2 §2). The routes use
the server's sign-in, session cookie, CSRF header on every POST and Host/Origin checks unchanged
(swarm/mdserver/server.py); a worktree is accepted only if `web.worktree()` lists it.

Which round: `pai worktree web --round ROUND.json` (web.round_file), else ROUND.json from $PAI_ROUND (a file or a
round folder) or, with $VAULT, the newest open round under <vault>/Agent Inbox (swarm/round.py find_round). A
round folder without ROUND.json (kept by hand) works too, without lane data. `?round=NAME` picks another round folder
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
        folder = os.path.dirname(os.path.abspath(path))
        if not os.path.exists(path) and os.path.isdir(folder) and NAME.match(os.path.basename(folder)):
            # a round folder kept by hand (no `pai round new`, so no ROUND.json): its proposals, sealed handoffs and
            # DECISIONS.md are still found; lane definitions and worktrees are not known
            return {"format": rnd.FORMAT, "version": rnd.VERSION, "round": os.path.basename(folder), "state_dir": folder,
                    "vault": os.path.dirname(os.path.dirname(folder)), "lanes": [], "_path": None, "no_round_json": True}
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


    # -- GET /api/round/decisions (R7-INB-010) ------------------------------------------------
    def decisions(self, q, sid):
        return round_decisions(self.round(q, required=True))

    # -- the boss view and developer notes (R7-INB-027) ----------------------------------------
    def lane_rows(self, r):
        """`pai round status` rows of the round's lanes (tmux and /proc only, no model); [] when they cannot be read."""
        if not (r or {}).get("lanes"):
            return []
        try:
            import rc
            import round_status
            return round_status.status(r, rc.Tmux(os.environ.get("PAI_ROUND_TMUX_SOCKET") or None))
        except Exception:  # noqa: BLE001  no tmux, a lane without a window: the boss view then just has no dialog rows
            return []

    def boss(self, q, sid):
        import review_notes
        r = self.round(q, required=True)
        return review_notes.boss(r, round_decisions(r)["pending"], self.lane_rows(r))

    def ledger(self, q, sid):
        import review_notes
        r = self.round(q, required=True)
        return review_notes.ledger(r)

    def notes(self, q, sid):
        import review_notes
        r = self.round(q, required=True)
        try:
            return {"format": "pai-round-notes", "version": 1, "round": r["round"],
                    "notes": review_notes.notes(r["state_dir"], q.get("dir", [""])[0] or None)}
        except review_notes.NoteError as e:
            raise server.Refused(e.status, str(e))

    def note(self, d, sid):
        import review_notes
        r = self.round({"round": [d.get("round") or ""]}, required=True)
        try:  # the author is the signed-in owner; the page cannot claim to be the mastermind
            return review_notes.write_note(r["state_dir"], str(d.get("dir") or ""), str(d.get("expect_sha") or ""),
                                           str(d.get("text") or ""), author="owner", via="web",
                                           target_ref=str(d.get("target_ref") or ""))
        except review_notes.NoteError as e:
            raise server.Refused(e.status, str(e))

    # -- POST routes (R7-INB-012) --------------------------------------------------------------
    def _proposal_path(self, r, d):
        rel = str(d.get("file") or "")
        want = os.path.realpath(os.path.join(r["state_dir"], rel))
        if not any(os.path.realpath(f) == want for f in agents_inbox.find_proposals(r["state_dir"])):
            raise server.Refused(404, "%s is not a proposal of round %s" % (rel, r["round"]))
        try:
            p = agents_inbox.read_proposal(want)
        except agents_inbox.ProposalError as e:
            raise server.Refused(409, str(e))
        if p["meta"]["id"] != d.get("id"):
            raise server.Refused(409, "%s is proposal %s, not %s" % (rel, p["meta"]["id"], d.get("id")))
        return want

    def _sheet(self, r, rel):
        import round_board
        for path in round_board.sheets(r):
            if rel and rel == os.path.relpath(path, r["state_dir"]):
                return path
        raise server.Refused(404, "%s is not a decision sheet of round %s" % (rel, r["round"]))

    def decide(self, d, sid):
        r = self.round({"round": [d.get("round") or ""]}, required=True)
        path = self._proposal_path(r, d)
        patch = d.get("patch")
        if patch is not None and not isinstance(patch, str):
            raise server.Refused(400, "patch is the edited patch text")
        try:
            res = agents_inbox.decide_proposal(path, str(d.get("action") or ""), str(d.get("expect_sha") or ""),
                                               by="owner (web)", reason=d.get("reason"),
                                               patch=patch.encode("utf-8") if patch is not None else None, via="web")
        except agents_inbox.ProposalError as e:
            raise server.Refused(409, str(e))
        ans = d.get("answer")
        if isinstance(ans, dict) and res["state"] != "unchanged":  # the page's one button does both (C3 A-6)
            choice = {"approved": "A 批准", "rejected": "B 拒绝", "modified": "C 修改"}[res["decision"]["decision"]]
            res["answer"] = self._answer(r, {"sheet": ans.get("sheet"), "id": res["id"], "sha": ans.get("sha"),
                                             "choice": choice, "note": "rules page, sealed_sha256 %s" %
                                             res["sealed_sha256"][:16]}, soft=True)
        return res

    def _answer(self, r, d, soft=False):
        import decide
        path = self._sheet(r, str(d.get("sheet") or ""))
        try:
            new, item = decide.answer(path, str(d.get("id") or ""), str(d.get("sha") or ""), str(d.get("choice") or ""),
                                      d.get("note") or None, write=True, via="web")
        except decide.DecideError as e:
            if soft:
                return {"state": "not answered", "why": str(e)}
            raise server.Refused(409, str(e))
        return {"state": "answered", "id": item["id"], "line": new.split("\n")[item["end"]].strip()}

    def answer(self, d, sid):
        return self._answer(self.round({"round": [d.get("round") or ""]}, required=True), d)

    def handoff(self, d, sid):
        r = self.round({"round": [d.get("round") or ""]}, required=True)
        parts = str(d.get("dir") or "").split("/")
        if len(parts) != 2 or not all(NAME.match(x) for x in parts):
            raise server.Refused(400, "dir is <lane>/<checkpoint> of this round")
        path = os.path.join(r["state_dir"], *parts)
        if not os.path.isfile(os.path.join(path, "SEAL.json")):
            raise server.Refused(404, "%s is not a sealed checkpoint" % "/".join(parts))
        action = {"approve": "approved", "approved": "approved", "reject": "rejected", "rejected": "rejected"}.get(
            d.get("action"))
        if not action:
            raise server.Refused(400, "action is approve or reject")
        h = agents_inbox._handoff()
        try:
            return h.decide(path, action, str(d.get("expect_sha") or ""), by="owner (web)",
                            reason=d.get("reason"))
        except h.HandoffError as e:
            raise server.Refused(409, str(e))


def round_decisions(r):
    """The union of the round's three kinds of pending decisions (AC-3), each with the sha the owner approves."""
    import round_board
    h = agents_inbox._handoff()
    sd = r["state_dir"]
    out = []
    for d in round_board.open_decisions(r):
        out.append({"kind": "decision", "id": d["id"], "title": d["title"], "text": d["text"], "sha": d["sha"],
                    "fields": d["fields"], "sheet": os.path.relpath(d["sheet"], sd)})
    for ln in sorted(os.listdir(sd)) if os.path.isdir(sd) else []:
        ld = os.path.join(sd, ln)
        if not NAME.match(ln) or os.path.islink(ld) or not os.path.isdir(ld):
            continue
        for cp in sorted(os.listdir(ld)):
            cd = os.path.join(ld, cp)
            if not (h.CHECKPOINT.fullmatch(cp) and os.path.isfile(os.path.join(cd, "SEAL.json"))):
                continue
            st = h.sealed_state(cd)
            if st["status"] in ("approved", "rejected") or st["approved"]:
                continue
            out.append({"kind": "handoff", "id": "%s/%s/%s" % (r["round"], ln, cp), "dir": "%s/%s" % (ln, cp),
                        "title": st["task"], "sha": st["handoff_sha256"], "status": st["status"],
                        "approval": st["approval"], "problems": st["problems"]})
    ib = agents_inbox.inbox(sd)
    for e in ib["proposals"]:
        if e["status"] in ("sealed", "stale"):
            out.append(dict(e, kind="proposal", sha=e["sealed_sha256"]))
    ids = {(x["kind"], x["id"]) for x in out}
    for x in out:
        if x["kind"] == "decision" and ("proposal", x["id"]) in ids:
            x["proposal"] = x["id"]  # the page answers it together with the proposal's own approval
    counts = {k: sum(1 for x in out if x["kind"] == k) for k in ("decision", "handoff", "proposal")}
    return {"format": "pai-round-decisions", "version": 1, "round": r["round"], "pending": out, "counts": counts,
            "unsealed_proposals": ib["unsealed"],
            "sources": ["pai decide list SHEET --open", "pai handoff list PROJECT (sealed, not approved)",
                        "pai agents inbox ROUND (sealed, not decided)"]}


def install(app, web):
    """Register the rules page and its routes on the `pai worktree web` app. Returns the RulesWeb."""
    rw = RulesWeb(web, getattr(web, "round_file", None))  # `pai worktree web --round ROUND.json` (RUL) sets web.round_file
    server.STATIC.update(STATIC)  # the page's own script and style, served like the editor's
    app.pages = dict(app.pages, **{"/rules": "rules.html"})
    app.get_routes.update({"/api/rules/effective": rw.effective, "/api/rules/inbox": rw.inbox,
                           "/api/round/decisions": rw.decisions, "/api/round/boss": rw.boss,
                           "/api/round/notes": rw.notes, "/api/round/ledger": rw.ledger})
    app.post_routes.update({"/api/rules/decide": rw.decide, "/api/round/handoff": rw.handoff,
                            "/api/round/answer": rw.answer, "/api/round/note": rw.note})
    return rw
