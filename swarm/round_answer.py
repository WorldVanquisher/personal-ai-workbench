"""pai round answer LANE --trust yes|no [--write]: the owner answers a lane's folder-trust dialog without opening tmux (R7-RUL-035, A5).

    pai round answer LANE --trust yes          preview: what the screen shows and the keys that would go in
    pai round answer LANE --trust yes --write  press them

This is the owner's command. The mastermind and the workers never run it (the manual says so); `pai round status` only
prints the exact line to run. The keys go in only when the screen, captured again just before, is the folder-trust
dialog (round_status.trust_prompt) of the same Claude process: nothing is sent to a permission box, a prompt or an
input box, and nothing is sent when the window is gone. After the keys the screen is read again: the dialog must be gone
(yes) or Claude must have exited (no). The answer is logged (the lane's events in ROUND.json and COORDINATOR-LOG.md).
Yes = "1" + Enter (Claude Code's first option, "Yes, I trust this folder"); no = "2" + Enter ("No, exit").
"""
import time

import round as rnd
import round_launch as rl
import round_status as rs

KEYS = {"yes": "1", "no": "2"}
POLL = 0.3


def shown(screen):
    lines = rs.lines_of(screen)
    return [l.strip() for l in lines[-12:] if l.strip()][:8]


def answer(r, ln, trust, write=False, wait=10.0, log=print, tmux=None):
    if trust not in KEYS:
        raise rnd.RoundError("--trust yes|no")
    tmux = tmux or rl.tmux_for()
    if not tmux.bin:
        raise rnd.RoundError("tmux is not installed")
    log("pai round answer %s --trust %s%s" % (ln["name"], trust, "" if write else "  (preview: add --write)"))
    row, w = rl.lane_state(tmux, ln)
    if not w:
        log("  NOT SENT: no tmux window %s" % ln.get("tmux_target"))
        return 1
    if not row.get("agent_pid"):
        log("  NOT SENT: no Claude runs in %s" % row["window"])
        return 1
    screen = rs.capture(tmux, w["pane_id"])
    if not rs.trust_prompt(screen):
        log("  NOT SENT: the screen of %s is not the folder-trust dialog (state %s%s); keys are sent to that dialog only" % (
            row["window"], row["state"], ", dialog %s" % row["dialog"] if row.get("dialog") else ""))
        return 1
    log("  screen   %s" % " | ".join(shown(screen)))
    log("  keys     %s then Enter, to Claude pid %s in %s (%s)" % (KEYS[trust], row["agent_pid"], row["window"],
                                                              "trust this folder" if trust == "yes" else "decline: Claude exits"))
    if not write:
        return 0
    pid = row["agent_pid"]
    row2, w2 = rl.lane_state(tmux, ln)  # once more, right before the keys
    if not w2 or w2["pane_id"] != w["pane_id"] or row2["agent_pid"] != pid or not rs.trust_prompt(rs.capture(tmux, w2["pane_id"])):
        log("  NOT SENT: the lane changed while checking; nothing was sent")
        return 1
    for key in (KEYS[trust], "Enter"):
        p = tmux.run("send-keys", "-t", w["pane_id"], key)
        if p.returncode != 0:
            log("  UNKNOWN: tmux send-keys failed (%s); look at the lane" % p.stderr.strip())
            rl.record_event(r, ln["name"], {"kind": "answer", "trust": trust, "state": "unknown", "pid": pid})
            return 1
        time.sleep(0.2)
    deadline = time.time() + max(0.0, wait)
    state = None
    while time.time() < deadline:
        row3, w3 = rl.lane_state(tmux, ln)
        if trust == "no":
            if not row3.get("agent_pid"):
                state = "exited"
                break
        elif row3.get("dialog") != "trust":
            state = "accepted"
            break
        time.sleep(POLL)
    rl.record_event(r, ln["name"], {"kind": "answer", "trust": trust, "state": state or "unknown", "pid": pid})
    if r.get("_path"):
        try:
            import round_board
            round_board.log_decision(r, "owner answered the folder-trust dialog of lane %s: %s" % (ln["name"], trust),
                                     "pai round answer --trust %s --write" % trust)
        except Exception as e:  # noqa: BLE001  the keys went in; a missing log line is reported
            log("  not logged to COORDINATOR-LOG.md: %s" % e)
    if not state:
        log("  UNKNOWN: the keys went in, but the dialog is still on the screen after %ds; look at the lane" % wait)
        return 1
    log("  answered %s: %s" % (trust, "the dialog is gone" if state == "accepted" else "Claude exited"))
    return 0


def main(a, r, cfg, out):
    log = lambda s: print(s, file=out, flush=True)  # noqa: E731
    return answer(r, rnd.lane(r, a.lane), a.trust, a.write, a.wait, log)
