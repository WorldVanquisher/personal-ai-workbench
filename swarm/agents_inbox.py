"""pai agents seal / inbox / approve / reject / modify / prplan: L3 proposals (R7 day-0 stub, R7P-DES-008/009).

Interface: Agent Inbox/R7-prep/design/B4-PROPOSAL-INBOX.md. Same approval rules as HANDOFF v2.
"""
import glob
import os

FORMAT = "pai-agents-proposal/1"
SEAL_FORMAT = "pai-agents-proposal-seal"
DECISION_FORMAT = "pai-agents-proposal-decision"
INBOX_FORMAT = "pai-agents-inbox"


class ProposalError(Exception):
    """A refusal; nothing was recorded."""


def find_proposals(round_dir):
    return sorted(glob.glob(os.path.join(round_dir, "*", "proposals", "AGENTS-*.md")))


def seal_proposal(md_path, repo=None, use_jev=False, now=None):
    raise ProposalError("stub: sealing is R7 work (B4 §3)")


def decide_proposal(md_path, action, expect_sha, by=None, reason=None, patch=None, via="cli", now=None):
    raise ProposalError("stub: approve/reject/modify is R7 work (B4 §4)")


def inbox(round_dir):
    files = find_proposals(round_dir)
    return {"format": INBOX_FORMAT, "version": 1, "round": os.path.basename(round_dir.rstrip("/")),
            "proposals": [], "unsealed": [{"file": os.path.relpath(f, round_dir), "why": "stub: not sealed"} for f in files],
            "counts": {"sealed": 0, "approved": 0, "rejected": 0, "modified": 0, "merged": 0}}


def decision_entries(inbox_doc):
    return []


def prplan(round_dir, repo, base=None):
    return {"format": "pai-agents-pr-plan", "version": 1, "commits": [], "refused": [], "conflicts": []}
