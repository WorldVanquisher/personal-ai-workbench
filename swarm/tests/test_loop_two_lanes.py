"""AC-2, the CI half (R7-INB-018): a whole round with two lanes and a FAKE Claude, steps 3 to 7 of the loop in
Agent Inbox/R7-prep/design/C1-ACCEPTANCE.md:

  3  LANES.toml (2 lanes) -> `pai round new --write`: two worktrees, each with its L2, both clean
  4  `pai round launch` both lanes (fake_claude_round in a real tmux; nothing real is started)
  5  each lane hands in a sealed checkpoint (`pai handoff seal`, 0 problems); one lane hands in an AGENTS proposal
  6  the owner decides on the one page (in-process server: login, CSRF, the sha that was shown)
  7  `pai agents prplan`, then `pai round close`: the checklist is green and the round is archived

No account, no network, no real agent, no JEV. The publish step (a draft PR on GitHub) is not run here: it needs a
remote on GitHub (the planned commit and its `pai worktree preview` / `publish` lines are checked instead).
The lanes' work is done by this test (the fake agent edits nothing), as in examples/two-lane-round/run.sh.
"""
import hashlib
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SWARM = os.path.dirname(HERE)
for d in (SWARM, os.path.join(SWARM, "mdserver"), HERE):
    if d not in sys.path:
        sys.path.insert(0, d)
import helpers  # noqa: E402

ROOT = os.path.dirname(SWARM)
PAI = os.path.join(ROOT, "bin", "pai.py")
LANES = ("alpha", "beta")
ID = {"alpha": "DEM-A", "beta": "DEM-B"}


def sha256_file(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def slurp(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


@helpers.needs_tmux
@unittest.skipUnless(sys.version_info >= (3, 11), "pai needs Python 3.11+")
class LoopTwoLanes(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pai-loop-", dir="/tmp"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        self.fake = os.path.join(self.tmp, "fake")
        os.makedirs(self.fake)
        self.bindir = os.path.join(self.tmp, "bin")
        os.makedirs(self.bindir)
        self.claude = os.path.join(self.bindir, "claude")
        shutil.copy(os.path.join(HERE, "fake_claude_round.py"), self.claude)
        os.chmod(self.claude, 0o755)
        tools = [os.path.dirname(shutil.which(t)) for t in ("git", "tmux", "ps", "bash") if shutil.which(t)]
        self.sock = os.path.join(self.tmp, "t.sock")
        # PAI_CONFIG: `pai round new` writes the core configuration; without this it would write the checkout's pai.local.toml
        self.env = {"PAI_CONFIG": os.path.join(self.tmp, "core.toml"), "HOME": self.home, "PATH": os.pathsep.join(dict.fromkeys(tools + ["/usr/bin", "/bin"])), "LANG": "C.UTF-8",
                    "TERM": "xterm", "PAI_ROUND_CLAUDE": self.claude, "PAI_ROUND_SHELL": shutil.which("bash"),
                    "FAKE_ROUND_DIR": self.fake, "PAI_SWARM_TMUX": shutil.which("tmux"), "PYTHONPATH": ROOT,
                    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0",
                    "GIT_AUTHOR_NAME": "Loop Test", "GIT_AUTHOR_EMAIL": "loop@example.invalid",
                    "GIT_COMMITTER_NAME": "Loop Test", "GIT_COMMITTER_EMAIL": "loop@example.invalid"}
        old = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)
        self.addCleanup(lambda: [os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v) for k, v in old.items()])
        import rc
        self.tmux = rc.Tmux(self.sock)  # after the environment: the tmux server inherits it
        self.addCleanup(lambda: subprocess.run(self.tmux.base + ["kill-server"], capture_output=True))
        self.demo = os.path.join(self.tmp, "demo")

    # -- helpers -------------------------------------------------------------------------------
    def pai(self, *args, cwd=None, ok=True, env=None):
        p = subprocess.run([sys.executable, "-B", PAI] + list(args), cwd=cwd or self.home, env=dict(self.env, **(env or {})),
                           capture_output=True, text=True, timeout=240, stdin=subprocess.DEVNULL)
        if ok:
            self.assertEqual(p.returncode, 0, "pai %s\n%s%s" % (" ".join(args), p.stdout, p.stderr))
        return p

    def git(self, cwd, *args):
        p = subprocess.run(["git", "-C", cwd] + list(args), capture_output=True, text=True, env=self.env)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.strip()

    def wait_until(self, fn, timeout=15.0):
        end = time.time() + timeout
        while time.time() < end:
            if fn():
                return True
            time.sleep(0.1)
        return False

    def step3_open_the_round(self):
        import guide
        self.guide = guide
        # steps 1-3 of `pai guide --round`: the project, LANES.toml with two lanes, `pai round new --write`, one proposal
        import argparse
        out = subprocess.run([sys.executable, "-B", "-c", "import argparse, sys; sys.path.insert(0, %r); import guide; sys.exit(guide.main("
                              "argparse.Namespace(dir=%r, cleanup=None, round=True, recovery=False, handoff=None)))" % (SWARM, self.demo)],
                             env=self.env, cwd=self.home, capture_output=True, text=True, timeout=240, stdin=subprocess.DEVNULL)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.project = os.path.join(self.demo, "project")
        self.vault = os.path.join(self.demo, "vault")
        self.rdir = os.path.join(self.vault, "Agent Inbox", "R-DEMO")
        import round as rnd
        self.rnd = rnd
        self.r = rnd.load_round(os.path.join(self.rdir, "ROUND.json"))
        self.assertEqual([l["name"] for l in self.r["lanes"]], list(LANES))
        for ln in self.r["lanes"]:  # worktrees are clean right after `round new`, with the L2 file in them
            self.assertTrue(os.path.isfile(os.path.join(ln["worktree"], "CLAUDE.local.md")))
            self.assertEqual(self.git(ln["worktree"], "status", "--porcelain"), "", ln["name"])
        self.cfg = os.path.join(self.tmp, "pai.toml")
        with open(self.cfg, "w", encoding="utf-8") as f:
            f.write('[projects.demo]\nname = "Demo"\nrepo = %s\nvault = %s\nmemory = "PAI/memory"\ninbox = "Agent Inbox"\n'
                    "budget_chars = 8000\n" % (json.dumps(self.project), json.dumps(self.vault)))
        os.makedirs(os.path.join(self.vault, "PAI", "memory"), exist_ok=True)

    def step4_launch_both(self):
        import round_launch as rl
        import round_status as rs
        self.lines = []
        for ln in self.r["lanes"]:
            self.assertEqual(rl.launch(self.r, ln, True, False, 15.0, self.lines.append, tmux=self.tmux), 0, self.lines)
        starts = [json.loads(l) for l in slurp(os.path.join(self.fake, "starts.jsonl")).splitlines()]
        self.assertEqual(sorted(os.path.realpath(s["cwd"]) for s in starts),
                         sorted(os.path.realpath(l["worktree"]) for l in self.r["lanes"]))
        rows = [rs.lane_status(ln, self.tmux, rs.processes()) for ln in self.r["lanes"]]
        self.assertTrue(self.wait_until(lambda: all(rs.lane_status(ln, self.tmux, rs.processes())["state"] == "idle"
                                                    for ln in self.r["lanes"])), rows)

    def step5_work_and_seal(self):
        for ln in self.r["lanes"]:
            name, pre = ln["name"], ID[ln["name"]]
            wt, work = ln["worktree"], ln["work_dir"]
            # the fake agent edits nothing: the test commits in the lane's worktree, within the lane's scope
            rel = "src/%s.py" % name if name == "alpha" else "docs/%s.md" % name
            os.makedirs(os.path.dirname(os.path.join(wt, rel)), exist_ok=True)
            with open(os.path.join(wt, rel), "w", encoding="utf-8") as f:
                f.write("# %s\n" % name)
            self.git(wt, "add", rel)
            self.git(wt, "commit", "-q", "-m", "%s: add %s" % (name, rel))
            self.assertEqual(self.git(wt, "status", "--porcelain"), "", "%s is clean after its commit" % name)
            ids = ["%s-%03d" % (pre, n) for n in (1, 2, 3)]
            q = ln["queue"]  # PFX-003: pai round new already made the lane's queue; the worker only marks it
            self.assertEqual(q, os.path.join(work, "queue"))
            os.makedirs(os.path.join(work, "cp-A"), exist_ok=True)
            ev = os.path.join(work, "cp-A", "tests-A.txt")
            with open(ev, "w", encoding="utf-8") as f:
                f.write("python3 -B -m unittest: OK (synthetic, fake agent)\n")
            for i in ids:
                self.pai("queue", "mark", q, i, "done", "--evidence", ev)
            table = self.pai("queue", "table", q).stdout.strip()
            log_sha = sha256_file(q + ".log")
            base = self.r["base_sha"]
            head = self.git(wt, "rev-parse", "HEAD")
            hand = os.path.join(work, "cp-A", "HANDOFF.md")
            os.makedirs(os.path.dirname(hand), exist_ok=True)
            with open(hand, "w", encoding="utf-8") as f:
                f.write(HANDOFF % dict(lane=name, last=ids[-1], base=base, head=head, queue=q, qsha=log_sha, table=table,
                                       ev="tests-A.txt", evsha=sha256_file(ev), now=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                       rel=rel, first=ids[0]))
            with open(os.path.join(work, "cp-A", "NEXT-PR.md"), "w", encoding="utf-8") as f:
                f.write(NEXT_PR % dict(lane=name, base=base, rel=rel, ids=", ".join(ids)))
            p = self.pai("--config", self.cfg, "handoff", "seal", "demo", hand, "--queue", q, "--item", ids[-1],
                         env={"PAI_CONFIG": self.cfg})
            self.assertIn("sealed", p.stdout)
            self.assertTrue(os.path.isfile(os.path.join(self.rdir, name, "cp-A", "SEAL.json")))

    def step5b_end_the_sessions(self):
        """Each sealed, idle lane ends its session with the guarded /exit (before the owner approves: approving rewrites the
        handoff's front matter, which `round stop` then reads as a changed seal)."""
        import round_stop
        import round_status as rs
        self.stop_lines = []
        for ln in self.r["lanes"]:
            self.assertEqual(round_stop.stop(self.r, ln, write=True, log=self.stop_lines.append, tmux=self.tmux), 0, self.stop_lines)
        self.assertTrue(self.wait_until(lambda: all(rs.lane_status(ln, self.tmux, rs.processes())["state"] in ("exited", "no-window")
                                                    for ln in self.r["lanes"])))

    def serve(self):
        import server
        import wtweb
        self.web = wtweb.WorktreeWeb(self.project)
        old = os.environ.get("PAI_ROUND")
        os.environ["PAI_ROUND"] = os.path.join(self.rdir, "ROUND.json")
        self.addCleanup(lambda: os.environ.pop("PAI_ROUND") if old is None else os.environ.__setitem__("PAI_ROUND", old))
        self.httpd = server.serve({"roots": [], "port": 0, "one_time_token": True}, "tok-loop", ready=self.web.install)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (self.httpd.shutdown(), self.httpd.server_close()))
        st, hdrs, _ = self.http("GET", "/open?t=tok-loop")
        self.assertEqual(st, 303)
        self.cookie = hdrs["Set-Cookie"].split(";")[0]
        self.csrf = self.http("GET", "/api/session", cookie=self.cookie)[2]["csrf"]

    def http(self, method, path, body=None, cookie=None, csrf=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        h = {"Host": "127.0.0.1:%d" % self.port}
        if cookie:
            h["Cookie"] = cookie
        if csrf:
            h["X-PAI-CSRF"] = csrf
        if body is not None:
            body = json.dumps(body)
            h["Content-Type"] = "application/json"
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        try:
            data = json.loads(data)
        except ValueError:
            pass
        return r.status, dict(r.getheaders()), data

    def get(self, path):
        st, _, d = self.http("GET", path, cookie=self.cookie)
        self.assertEqual(st, 200, d)
        return d

    def post(self, path, body):
        st, _, d = self.http("POST", path, body, cookie=self.cookie, csrf=self.csrf)
        self.assertEqual(st, 200, d)
        return d

    def step6_decide_on_the_page(self):
        self.serve()
        sheet = os.path.join(self.rdir, "DECISIONS.md")
        with open(sheet, "w", encoding="utf-8") as f:
            f.write("- [ ] **DEM-D1 Ship the demo?**：x\n  - 选项：A yes；B no\n  - 推荐：A\n  - 默认：A\n")
        pend = self.get("/api/round/decisions")
        kinds = sorted((x["kind"], x["id"]) for x in pend["pending"])
        self.assertEqual(kinds, [("decision", "DEM-D1"), ("handoff", "R-DEMO/alpha/cp-A"), ("handoff", "R-DEMO/beta/cp-A"),
                                 ("proposal", "DEM-A-P001")])
        boss = {l["lane"]: l for l in self.get("/api/round/boss")["lanes"]}
        for name in LANES:  # sealed, done, nothing accepted yet: the owner can accept
            self.assertEqual((boss[name]["state"], boss[name]["accept"]["state"]), ("waiting for you", "yes"), name)
        for x in pend["pending"]:
            if x["kind"] == "handoff":
                self.post("/api/round/handoff", {"dir": x["dir"], "action": "approve", "expect_sha": x["sha"]})
            elif x["kind"] == "proposal":
                self.post("/api/rules/decide", {"id": x["id"], "file": x["file"], "action": "approve", "expect_sha": x["sha"]})
            else:
                self.post("/api/round/answer", {"sheet": x["sheet"], "id": x["id"], "sha": x["sha"], "choice": "A"})
        self.assertEqual(self.get("/api/round/decisions")["pending"], [], "nothing is left to decide")
        led = {e["id"]: e for e in self.get("/api/round/ledger")["entries"]}
        self.assertTrue(all(e["state"] == "decided" and e["decided_by"]["via"] == "web" for e in led.values()), led)
        boss = {l["lane"]: l for l in self.get("/api/round/boss")["lanes"]}
        self.assertEqual({n: boss[n]["accept"]["state"] for n in LANES}, {n: "already accepted" for n in LANES})

    def step7_plan_and_close(self):
        p = self.pai("agents", "prplan", self.rdir, "--repo", self.project, "--json")
        plan = json.loads(p.stdout)
        self.assertEqual([c["id"] for c in plan["commits"]], ["DEM-A-P001"])
        self.assertEqual(plan["conflicts"], [])
        self.assertTrue(any("publish" in s for s in plan["steps"]), plan["steps"])  # the draft-PR step is printed, not run
        c = self.pai("round", "close", os.path.join(self.rdir, "ROUND.json"), "--write", ok=False,
                     env={"PAI_SWARM_TMUX_SOCKET": self.sock})
        out = c.stdout + c.stderr
        for ln in self.r["lanes"]:
            self.assertFalse(os.path.exists(ln["worktree"]) and self.git(ln["worktree"], "status", "--porcelain"), out)
        self.assertIn("done 3, prototype 0, blocked 0, owner-only 0, doing 0, todo 0", out)  # the lanes' own queues
        self.assertNotIn("没有 queue", out)
        self.assertEqual(c.returncode, 0, out)
        self.assertEqual(self.rnd.load_round(os.path.join(self.rdir, "ROUND.json")).get("status"), "closed", out)
        for ln in self.r["lanes"]:  # branches stay: every commit stays reachable
            self.assertTrue(self.git(self.project, "rev-parse", "--verify", "refs/heads/" + ln["branch"]))

    def test_the_whole_loop_with_a_fake_agent(self):
        self.step3_open_the_round()
        self.step4_launch_both()
        self.step5_work_and_seal()
        self.step5b_end_the_sessions()
        self.step6_decide_on_the_page()
        self.step7_plan_and_close()


HANDOFF = """---
format: pai-handoff/2
status: draft
approved: false
project: demo
round: R-DEMO
lane: %(lane)s
checkpoint: cp-A
task: %(last)s
base_sha: %(base)s
head_sha: %(head)s
queue: %(queue)s
queue_sha256: %(qsha)s
created: %(now)s
generator: worker
---

# R-DEMO %(lane)s, cp-A

## Summary

Lane %(lane)s did its three items with a fake agent: one file, %(rel)s, committed on the lane's branch. Nothing else was changed.

## State

| State | Value | Source |
| --- | --- | --- |
| Implementation | %(rel)s committed on the lane branch | self-report |
| Validation | synthetic check only | fake agent |
| Commit | one commit on the lane branch | self-report |
| Merge | not merged | self-report |
| Deployment | none | self-report |

Usage: fake agent, no cost.

## Items

%(table)s

## Evidence

- %(ev)s  %(evsha)s  synthetic test output

## Decisions within authority

- none

## Decisions for the owner

none

## Blockers

none

## Next

Wait for the owner's approval of this checkpoint.
"""

NEXT_PR = """# NEXT-PR (%(lane)s, cp-A)

## Branch

`worker/R-DEMO/%(lane)s` from `%(base)s` into `main`.

## Commits

### 1 %(lane)s: add the demo file
```
git add %(rel)s
```
message:
```
%(lane)s: add the demo file

Items: %(ids)s.
```

## PR body

Adds %(rel)s for the demo round.

## Checks before merge

- `python3 -B -m unittest`

## Not included

- nothing else
"""


if __name__ == "__main__":
    unittest.main()
