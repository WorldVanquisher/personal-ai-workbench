"""pai rules show / GET /api/rules/effective: the rules a worker really sees (R7 day-0 stub, R7P-DES-007/009).

Interface: Agent Inbox/R7-prep/design/B3-RULES-VIEW.md. The stub lists the loaded files by the documented
rules and returns no rules yet; the page can render its frame and the warnings.
"""
import datetime
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import agents_plan  # noqa: E402

FORMAT, VERSION = "pai-rules-view", 1
ROLE = {"AGENTS.md": "L0", "CLAUDE.md": "L0", ".claude/CLAUDE.md": "L0", "CLAUDE.local.md": "L2",
        "AGENTS.override.md": "L2"}


def loaded_files(worktree, agent="claude", settings=None):
    det = agents_plan.detect(worktree)
    reads = det["readers"]["claude-code" if agent == "claude" else "codex"]["reads"]
    out = []
    for f in det["files"]:
        out.append({"path": f["path"], "role": ROLE.get(f["path"]), "loaded": f["path"] in reads,
                    "how": "direct" if f["path"] in reads else None, "sha256": f.get("sha256"),
                    "bytes": f.get("bytes"), "evidence": "docs (stub)"})
    return out


def extract_rules(path, text, layer, origin_map=()):
    return []


def find_conflicts(rules, practice=()):
    return []


def effective_rules(worktree, agent="claude", round_rec=None, split=None, settings=None):
    files = loaded_files(worktree, agent, settings)
    warn = []
    if agent == "claude" and any(f["path"] == "AGENTS.md" and not f["loaded"] for f in files):
        warn.append({"code": "l0-not-loaded", "message": "AGENTS.md exists but Claude Code does not load it here"})
    return {"format": FORMAT, "version": VERSION,
            "generated": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "worktree": os.path.realpath(worktree), "agent": agent, "round": (round_rec or {}).get("round"),
            "loader": {"rule_set": "stub", "files": files, "warnings": warn},
            "rules": [], "conflicts": [], "staleness": None, "budget": None, "launch": None,
            "proposals": {"open": 0, "href": None}, "counts": {"L0": 0, "L1": 0, "L2": 0, "conflicts": 0}}


def install(app, web):
    """Register the routes on the `pai worktree web` app (one line in wtweb.install)."""
    app.get_routes.update({"/api/rules/effective": lambda q, sid: effective_rules(
        web.worktree(q.get("wt", [""])[0])[0]["path"], q.get("agent", ["claude"])[0])})
