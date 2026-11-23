"""pai round l2: each lane's L2 instructions in a git-excluded file of its worktree (R7 day-0 stub, R7P-DES-006/009).

Interface: docs in Agent Inbox/R7-prep/design/B2-L2-GENERATION.md. This stub returns well-formed values so that
round, the rules page and the inbox can be wired on day 0; write_l2 writes nothing yet.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import agents_plan  # noqa: E402

try:
    import tomllib
except ImportError:  # pragma: no cover
    tomllib = None

FORMAT, VERSION = "pai-lane-l2", 1
LANES_FORMAT = "pai-lanes/1"
TEMPLATE = "lane-l2.md"
TARGET = {"claude": "CLAUDE.local.md", "codex": "AGENTS.override.md"}


class L2Error(Exception):
    """A refusal; nothing was written. The message says what to do."""


def load_lanes(path):
    with open(path, "rb") as f:
        d = tomllib.load(f)
    if d.get("format") != LANES_FORMAT:
        raise L2Error("%s is not a %s file" % (path, LANES_FORMAT))
    base = d.get("defaults") or {}
    lanes = {n: dict(base, **v, name=n) for n, v in (d.get("lanes") or {}).items()}
    return {"round": d.get("round"), "defaults": base, "lanes": lanes}


def choose_target(agent, entry):
    if agent not in TARGET:
        raise L2Error("agent %r: claude or codex" % agent)
    have = {f["path"]: f for f in entry.get("files", [])}
    claude_md = "CLAUDE.md" in have or ".claude/CLAUDE.md" in have
    return {"file": TARGET[agent],
            "import_agents": agent == "claude" and not claude_md and "AGENTS.md" in have,
            "embed_l0": agent == "codex", "fallback": None,
            "why": "stub: documented rules only (A2 C7, X2); not a real run"}


def plan_l2(round_rec, lane, template=None, repo_split=None):
    ln = next((x for x in round_rec.get("lanes", []) if x["name"] == lane), None)
    if ln is None:
        raise L2Error("round has no lane %r" % lane)
    target = choose_target((ln.get("def") or {}).get("agent", "claude"), agents_plan.detect(ln["worktree"]))
    text = ("@AGENTS.md\n\n" if target["import_agents"] else "") + "<!-- pai:managed:begin %s/%d stub -->\n" \
        "## This lane (pai): %s\n<!-- pai:managed:end -->\n" % (FORMAT, VERSION, lane)
    return {"lane": lane, "worktree": ln["worktree"], "target": target, "text": text,
            "sha256": agents_plan.sha(text), "inputs": {}, "l0": None, "budget": {"codex_bytes": 0, "over": False},
            "existing": {"sha256": None, "pai_written": False}, "diff": [], "exclude_needed": True,
            "tracked": False, "problems": []}


def write_l2(plan):
    return {"written": False, "exclude_added": False, "l2_json": None, "why": "stub: R7 implements the write"}


def check_l2(round_rec, lane):
    return []


def l2_add_dirs(round_rec, lane):
    ln = next((x for x in round_rec.get("lanes", []) if x["name"] == lane), {})
    return [p for p in (ln.get("handoff_dir"), ln.get("work_dir")) if p]
