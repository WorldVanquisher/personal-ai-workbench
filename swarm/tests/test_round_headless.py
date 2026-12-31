"""NIGHT-20261130 PFX-011 (cold start P11): `pai round launch LANE --headless` runs `claude -p` with the guard and a
budget cap and records the cost. A stand-in claude written by the test; no model, no network, no tmux needed."""
import json
import os
import signal
import stat
import subprocess
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_round_l2 import L2Fixture, read_text  # noqa: E402
from test_round_new import needs_git, rnd  # noqa: E402
import round_collect  # noqa: E402
import round_headless  # noqa: E402

FAKE = '''#!%s
import json, os, signal, subprocess, sys, time
d = os.environ["FAKE_HEADLESS"]
if sys.argv[1:2] == ["--version"]:  # the version check before a launch (Claude Code 2.1.295+ for the guard's onFailure)
    with open(os.path.join(d, "version.jsonl"), "a") as f:
        f.write(json.dumps({"argv": sys.argv[1:]}) + "\\n")
    print(os.environ.get("FAKE_CLAUDE_VERSION", "2.1.332 (Claude Code) [fake]"))
    sys.exit(0)
if sys.argv[1:3] == ["auth", "status"]:  # the sign-in check before a launch: answered from behavior.json "auth", logged apart
    ab = json.load(open(os.path.join(d, "behavior.json"))).get("auth", {}) if os.path.exists(os.path.join(d, "behavior.json")) else {}
    with open(os.path.join(d, "auth.jsonl"), "a") as f:
        f.write(json.dumps({"argv": sys.argv[1:], "stdin_tty": sys.stdin.isatty()}) + "\\n")
    time.sleep(ab.get("sleep", 0))
    print(ab.get("out", json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "someone@example.invalid"})), flush=True)
    if ab.get("err"):
        print(ab["err"], file=sys.stderr, flush=True)
    sys.exit(ab.get("exit", 0))
text = sys.stdin.read()
with open(os.path.join(d, "calls.jsonl"), "a") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd(), "stdin": text,
                        "agent_env": sorted(k for k in os.environ if k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")),
                        "tmpdir": os.environ.get("TMPDIR"), "run_id": os.environ.get("PAI_RUN_ID"),
                        "tmux_tmpdir": os.environ.get("TMUX_TMPDIR"), "tmux_env": [k for k in ("TMUX", "TMUX_PANE") if k in os.environ]}) + "\\n")
b = {}
if os.path.exists(os.path.join(d, "behavior.json")):
    b = json.load(open(os.path.join(d, "behavior.json")))
if b.get("move"):  # a folder taken away while the run is going: [from, to]
    os.rename(*b["move"])
pids = {}
if b.get("setsid"):  # a child that leaves claude's process group, as a test run's helper may
    pids["setsid"] = subprocess.Popen(["sleep", "300"], start_new_session=True).pid
if b.get("nohup"):
    pids["nohup"] = subprocess.Popen(["nohup", "sleep", "300"], start_new_session=True, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL).pid
if b.get("tmux"):  # a tmux server whose socket lies in the run's own TMPDIR
    subprocess.run(["tmux", "new-session", "-d", "sleep 300"], check=True)  # the socket goes to TMUX_TMPDIR
    pids["tmux"] = int(subprocess.run(["tmux", "display-message", "-p", "#{pid}"], capture_output=True, text=True).stdout)
if b.get("write"):  # work in the worktree that has not been committed
    with open(os.path.join(os.getcwd(), b["write"]), "w") as f:
        f.write("work in progress\\n")
if b.get("err"):
    print(b["err"], file=sys.stderr, flush=True)
if b.get("scratch"):
    with open(os.path.join(os.environ["TMPDIR"], "scratch.txt"), "w") as f:
        f.write("x")
with open(os.path.join(d, "pids.json"), "w") as f:
    json.dump(pids, f)
if b.get("note_term"):  # a claude that gets SIGTERM and says so before it goes
    def on_term(signum, frame):
        open(os.path.join(d, "got-term"), "w").close()
        sys.exit(0)
    signal.signal(signal.SIGTERM, on_term)
if b.get("ignore_term"):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
def emit(ev):  # stream-json: one event per line, flushed at once
    print(json.dumps(ev), flush=True)
def assistant(*blocks):
    return {"type": "assistant", "message": {"role": "assistant", "content": list(blocks)}, "session_id": "s-1"}
if not b.get("no_stream"):
    emit({"type": "system", "subtype": "init", "session_id": "s-1", "tools": ["Bash", "Read"]})
for turn in b.get("turns", []):  # [{"text": ..., "tools": [names]}]: what claude did before it stopped
    emit(assistant(*([{"type": "text", "text": turn["text"]}] if turn.get("text") else []),
                   *[{"type": "tool_use", "id": "t", "name": n, "input": {"command": "SECRET-ARGUMENT"}} for n in turn.get("tools", [])]))
    emit({"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": "SECRET-RESULT"}]}})
for text in b.get("refusals", []):  # tool calls that were refused: a tool_use and its result, marked is_error
    emit(assistant({"type": "tool_use", "id": "r", "name": "Bash", "input": {"command": "SECRET-COMMAND"}}))
    emit({"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "is_error": True, "content": text}]}})
if b.get("not_refused"):  # a successful result that merely holds the words (a file that was read)
    emit({"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": [{"type": "text", "text": b["not_refused"]}]}]}})
for ev in b.get("rate_events", []):  # claude's own rate_limit_event lines (P26A-001), as the test builds them
    emit(ev)
if b.get("auth_failed"):  # as Claude Code 2.1.332 writes it when the login has expired (12-13)
    emit(dict(assistant({"type": "text", "text": b["result"]}), error="authentication_failed"))
if b.get("tick"):  # an event every `tick` seconds for `ticks` times: a run that is working
    for i in range(b.get("ticks", 1)):
        time.sleep(b["tick"])
        emit(assistant({"type": "text", "text": "step " + str(i)}))
if b.get("cut"):  # a line cut off in the middle, as a kill may leave it
    sys.stdout.write('{"type": "assistant", "message": {"content": [{"type": "te'); sys.stdout.flush()
time.sleep(b.get("sleep", 0))
if not b.get("silent"):
    print(json.dumps({"type": "result", "subtype": b.get("subtype", "success"), "is_error": b.get("is_error", False),
                      "session_id": "s-1", "num_turns": 3, "total_cost_usd": b.get("cost", 0.25), "result": b.get("result", "done")}), flush=True)
sys.exit(b.get("exit", 0))
'''


RUNNER_DENY = [  # the deny list of the NAS runner (bench runner.py), copied here word for word
    "WebFetch", "WebSearch", "Bash(git push:*)", "Bash(git remote:*)", "Bash(curl:*)", "Bash(wget:*)", "Bash(ssh:*)",
    "Bash(scp:*)", "Bash(rsync:*)", "Bash(sudo:*)", "Bash(su:*)", "Bash(rm -rf /:*)", "Bash(rm -rf ~:*)",
    "Bash(crontab:*)", "Bash(systemctl:*)", "Bash(docker:*)", "Bash(pip install:*)", "Bash(npm install:*)",
    "Bash(printenv:*)", "Bash(env)"]
# D6: the writing forms that the prefix rule `Bash(git apply --check:*)` would let through
APPLY_DENY = ["Bash(git apply * --ap*)", "Bash(git apply * --ind*)", "Bash(git apply * --ca*)", "Bash(git apply * --3*)",
              "Bash(git apply * -3*)", "Bash(git apply * --rej*)", "Bash(git apply * --int*)", "Bash(git apply * --bu*)"]
BUILT_IN_DENY = RUNNER_DENY + APPLY_DENY
# O14 (PAIR12 wisoallow I3): read-only rules every headless run allows, after the owner's; written out here on purpose
DEFAULTS = ["Bash(git apply --check:*)", "Bash(git status:*)", "Bash(git log:*)", "Bash(git show:*)"]


@needs_git
@unittest.skipIf(os.name == "nt", "headless launch uses POSIX process groups and file locks")
class Headless(L2Fixture):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.new("--lanes", self.lanes_file())[0], 0)
        self.file = os.path.join(self.vault, "Agent Inbox", "R9-TEST", "ROUND.json")
        self.fake = os.path.join(self.tmp, "fake")
        os.makedirs(self.fake)
        prog = os.path.join(self.fake, "claude")
        with open(prog, "w") as f:
            f.write(FAKE % sys.executable)
        os.chmod(prog, os.stat(prog).st_mode | stat.S_IXUSR)
        env = mock.patch.dict(os.environ, {"PAI_ROUND_CLAUDE": prog, "FAKE_HEADLESS": self.fake, "CLAUDECODE": "1",
                                           "PAI_ROUND_TMUX_SOCKET": os.path.join(self.tmp, "no-tmux.sock")})
        env.start()
        self.addCleanup(env.stop)

    def go(self, *extra, lane="alpha"):
        return self.run_round("launch", lane, "--round-file", self.file, "--headless", *extra)

    def calls(self):
        p = os.path.join(self.fake, "calls.jsonl")
        return [json.loads(x) for x in read_text(p).splitlines()] if os.path.exists(p) else []

    def behave(self, **b):
        with open(os.path.join(self.fake, "behavior.json"), "w") as f:
            json.dump(b, f)

    def lane(self):
        return rnd.load_round(self.file)["lanes"][0]

    def test_a_budget_is_required_and_must_be_positive(self):
        for extra in ((), ("--max-budget-usd", "0"), ("--max-budget-usd", "-1"), ("--max-budget-usd", "nan")):
            code, out, err = self.go(*extra, "--write")
            self.assertEqual(code, 2, (extra, out, err))
            self.assertIn("budget", err)
        self.assertEqual(self.calls(), [])

    def test_round_toml_can_add_the_round_documents(self):  # a12 F2
        cfg = os.path.join(self.tmp, "docs.toml")
        with open(cfg, "w") as f:
            f.write("[run]\nadd_round_docs = true\n")
        state = os.path.dirname(self.file)
        code, out, err = self.go("--max-budget-usd", "2")
        self.assertNotIn("--add-dir %s " % state, out)
        code, out, err = self.run_round("--config", cfg, "launch", "alpha", "--round-file", self.file, "--headless",
                                        "--max-budget-usd", "2")
        self.assertEqual(code, 0, out + err)
        self.assertIn("--add-dir %s " % state, out)
        self.assertEqual(self.calls(), [])

    def test_the_preview_starts_nothing(self):
        code, out, err = self.go("--max-budget-usd", "2")
        self.assertEqual(code, 0, out + err)
        self.assertIn("--max-budget-usd 2", out)
        self.assertEqual(self.calls(), [])
        self.assertFalse(os.path.exists(os.path.join(self.lane()["work_dir"], "guard-settings.json")))

    def test_a_run_gets_the_prompt_the_guard_and_the_cap_and_the_cost_is_recorded(self):
        code, out, err = self.go("--max-budget-usd", "2.5", "--write")
        self.assertEqual(code, 0, out + err)
        ln = self.lane()
        (call,) = self.calls()
        argv = call["argv"]
        self.assertEqual(argv[:4], ["-p", "--output-format", "stream-json", "--verbose"])
        self.assertEqual(argv[argv.index("--max-budget-usd") + 1], "2.5")
        guard = argv[argv.index("--settings") + 1]
        self.assertIn("round_guard.py", read_text(guard))
        self.assertIn(ln["handoff_dir"], argv)
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "acceptEdits")
        self.assertFalse([a for a in argv if "dangerously" in a or "bypass" in a])
        self.assertEqual(call["stdin"], read_text(ln["prompt_file"]))
        self.assertEqual(os.path.realpath(call["cwd"]), os.path.realpath(ln["worktree"]))
        self.assertEqual(call["agent_env"], [])
        self.assertEqual((ln["headless"]["session_id"], ln["headless"]["usd"], ln["headless"]["runs"]), ("s-1", 0.25, 1))
        self.assertEqual([e["kind"] for e in ln["events"]], ["headless-start", "headless"])
        self.assertIn("0.2500 USD", out)
        r = rnd.load_round(self.file)
        self.assertEqual(round_collect.lane_usage(r, r["lanes"][0], 0.0)["claude_p_usd"], 0.25)

    def test_a_resume_continues_the_session_and_counts_only_the_new_cost(self):
        code, out, err = self.go("--max-budget-usd", "2", "--resume", "--write")
        self.assertEqual(code, 2, out + err)
        self.assertEqual(self.go("--max-budget-usd", "2", "--write")[0], 0)
        self.behave(cost=0.4)  # the session's total so far
        code, out, err = self.go("--max-budget-usd", "2", "--resume", "--write")
        self.assertEqual(code, 0, out + err)
        call = self.calls()[-1]
        self.assertEqual(call["argv"][call["argv"].index("--resume") + 1], "s-1")
        self.assertIn("继续", call["stdin"])
        ln = self.lane()
        self.assertEqual((ln["headless"]["usd"], ln["headless"]["runs"]), (0.4, 2))
        r = rnd.load_round(self.file)
        self.assertAlmostEqual(round_collect.lane_usage(r, r["lanes"][0], 0.0)["claude_p_usd"], 0.4)

    def test_without_allow_rules_the_preview_warns_and_passes_only_the_read_only_defaults(self):
        code, out, err = self.go("--max-budget-usd", "1")
        self.assertEqual(code, 0, out + err)
        self.assertIn("WARNING  permission mode acceptEdits and no allow rule", out)
        self.assertIn("  allow    4 built-in read-only rule(s) and 0 from round.toml [headless] allowed_tools: " + ", ".join(DEFAULTS), out)
        self.assertEqual(self.go("--max-budget-usd", "1", "--write")[0], 0)
        self.assertEqual(self.argv_groups(self.calls()[-1]["argv"])[0]["--allowedTools"], DEFAULTS)

    def test_the_owners_allow_rules_are_passed_and_a_rule_for_everything_is_refused(self):
        import round_headless
        ln = self.lane()
        st = {"model": None, "effort": None}
        rules = ["Bash(go test:*)", "Read(//a folder/**)"]
        argv = round_headless.command(ln, [], st, 1.0, "s.json", None, round_headless.allowed_of(
            {"headless": {"allowed_tools": rules}}))
        i = argv.index("--allowedTools")
        self.assertEqual(argv[i + 1:i + 2 + len(rules) + len(DEFAULTS)], rules + DEFAULTS + ["--disallowedTools"])  # S1: a flag follows the variadic values
        for bad in ("Bash", "Bash(*)", "--dangerously-skip-permissions"):
            with self.assertRaises(rnd.RoundError):
                round_headless.allowed_of({"headless": {"allowed_tools": [bad]}})

    # ---- S1 (NIGHT-20261207): the MCP gate and the deny list of the NAS runner, in every headless run ----

    def argv_groups(self, argv):
        """How claude's option parser reads argv: {flag: [values up to the next token that starts with "-"]}, the tokens
        of every variadic flag (their values run on until a flag), and what is left over as positional."""
        groups, positional, flag = {}, [], None
        for tok in argv:
            if tok.startswith("-"):
                flag = tok
                groups.setdefault(flag, [])
            elif flag is None:
                positional.append(tok)
            else:
                groups[flag].append(tok)
        return groups, positional

    def toml(self, body):
        path = os.path.join(self.tmp, "guard.toml")
        with open(path, "w") as f:
            f.write(body)
        return path

    def go_cfg(self, body, *extra):
        return self.run_round("--config", self.toml(body), "launch", "alpha", "--round-file", self.file, "--headless",
                              "--max-budget-usd", "2", *extra)

    def test_the_run_is_the_stand_in_and_every_run_has_strict_mcp_and_the_runner_deny_list(self):
        import round_headless
        import round_launch
        self.assertEqual(os.path.realpath(round_launch.claude_program()), os.path.realpath(os.path.join(self.fake, "claude")))
        code, out, err = self.go("--max-budget-usd", "2", "--write")
        self.assertEqual(code, 0, out + err)
        (call,) = self.calls()  # the stand-in wrote this record: no other claude ran
        argv = call["argv"]
        groups, positional = self.argv_groups(argv)
        self.assertEqual(positional, [])
        self.assertEqual(argv.count("--strict-mcp-config"), 1)
        self.assertNotIn("--mcp-config", argv)  # no server is named: none loads
        self.assertEqual(groups["--disallowedTools"], BUILT_IN_DENY)
        self.assertEqual(list(round_headless.DENY), BUILT_IN_DENY)

    def test_the_writing_forms_of_git_apply_check_meet_a_deny_rule_and_the_guard_and_the_reading_ones_neither(self):
        import fnmatch
        import guard
        import round_headless
        globs = [r[len("Bash("):-1] for r in round_headless.DENY if r.startswith("Bash(git apply ")]
        for flag in ("--apply", "--index", "--cached", "--3way", "-3", "--reject", "--ap", "--ind", "--cac", "--3", "--rej",
                     "--intent-to-add", "--build-fake-ancestor=x"):
            for cmd in ("git apply --check %s fix.patch" % flag, "git apply --check fix.patch %s" % flag):
                self.assertTrue(any(fnmatch.fnmatchcase(cmd, g) for g in globs), cmd)
                self.assertIsNotNone(guard.check_command(cmd), cmd)
        for cmd in ("git apply --check fix.patch", "git apply --check -p1 a/b-3.patch", "git apply --stat --check apply-index.patch"):
            self.assertFalse(any(fnmatch.fnmatchcase(cmd, g) for g in globs), cmd)
            self.assertIsNone(guard.check_command(cmd), cmd)

    def test_an_expired_login_is_named_at_the_end_of_the_run_and_by_wait(self):
        said = "Failed to authenticate: this login reached its time limit and cannot be renewed. Run `claude auth login` to sign in again"
        self.behave(auth_failed=True, is_error=True, exit=1, cost=0, result=said + "\nTOKEN=abcdefghijklmnopqrstuvwxyz0123456789")
        code, out, err = self.go("--max-budget-usd", "2", "--write")
        self.assertEqual(code, 1, out + err)
        lines = out.splitlines()
        i = next(n for n, x in enumerate(lines) if x.startswith("  ended    exit 1"))
        self.assertTrue(lines[i + 1].startswith("  reason   claude said: " + said), lines[i + 1])
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz0123456789", out)
        self.assertIn("`claude auth login`", lines[i + 2])
        self.assertTrue(lines[i + 2].startswith("  login    claude's sign-in on this machine is not valid"), lines[i + 2])
        code, waited, err = self.run_round("wait", "alpha", "--round-file", self.file)
        self.assertEqual(code, 1, waited + err)
        self.assertIn(lines[i + 1], waited.splitlines())
        self.assertIn(lines[i + 2], waited.splitlines())

    def test_another_error_is_quoted_without_the_login_line_and_a_good_run_has_neither(self):
        self.behave(is_error=True, exit=1, result="usage limit reached \x1b[31m " + "x" * 400)
        code, out, err = self.go("--max-budget-usd", "2", "--write")
        self.assertEqual(code, 1, out + err)
        (line,) = [x for x in out.splitlines() if x.startswith("  reason ")]
        self.assertIn("claude said: usage limit reached", line)
        self.assertNotIn("\x1b", line)
        self.assertLess(len(line), 300)
        self.assertLessEqual(len(line.split("claude said: ", 1)[1]), round_headless.REASON_MAX)
        self.assertNotIn("  login  ", out)
        self.behave(result="Failed to authenticate: only words in a good answer")
        code, out, err = self.go("--max-budget-usd", "2", "--write")
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("  reason ", out)
        self.assertNotIn("  login  ", out)

    def test_the_variadic_flags_are_each_followed_by_a_flag_also_on_resume(self):
        mcp = os.path.join(self.tmp, "mcp.json")
        with open(mcp, "w") as f:
            f.write('{"mcpServers": {}}')
        body = '[headless]\nmcp_config = "%s"\nallowed_tools = ["Bash(go test:*)"]\ndisallowed_tools = ["Bash(make deploy:*)"]\n' % mcp
        self.assertEqual(self.go_cfg(body, "--write")[0], 0)
        self.assertEqual(self.go_cfg(body, "--resume", "--write")[0], 0)
        first, second = self.calls()
        self.assertNotIn("--resume", first["argv"])
        for call in (first, second):
            argv = call["argv"]
            groups, positional = self.argv_groups(argv)
            self.assertEqual(positional, [])
            for flag in ("--allowedTools", "--disallowedTools", "--mcp-config", "--add-dir"):
                last = max(i for i, a in enumerate(argv) if a == flag)
                end = last + 1
                while end < len(argv) and not argv[end].startswith("-"):
                    end += 1
                self.assertLess(end, len(argv), (flag, argv))  # a flag follows: nothing runs on after the values
            self.assertEqual(groups["--mcp-config"], [mcp])
            self.assertIn("--strict-mcp-config", argv)
            self.assertEqual(groups["--allowedTools"], ["Bash(go test:*)"] + DEFAULTS)
            self.assertEqual(groups["--disallowedTools"], BUILT_IN_DENY + ["Bash(make deploy:*)"])
        self.assertEqual(self.argv_groups(second["argv"])[0]["--resume"], ["s-1"])

    def test_round_toml_adds_to_the_deny_list_and_cannot_take_a_built_in_rule_away(self):
        import round_headless
        for body in ('[headless]\ndisallowed_tools = ["Bash(make deploy:*)", "WebFetch"]\n',
                     '[headless]\ndisallowed_tools = []\n', '[headless]\nstrict_mcp_config = false\n'):
            self.assertEqual(self.go_cfg(body, "--write")[0], 0, body)  # the last key is unknown: doctor says so, launch ignores it
        first, second, third = self.calls()
        self.assertIn("--strict-mcp-config", third["argv"])
        self.assertEqual(self.argv_groups(first["argv"])[0]["--disallowedTools"], BUILT_IN_DENY + ["Bash(make deploy:*)"])  # WebFetch once
        self.assertEqual(self.argv_groups(second["argv"])[0]["--disallowedTools"], BUILT_IN_DENY)
        cfg = {"headless": {"disallowed_tools": ["Bash(make deploy:*)"], "deny_builtin": False, "strict_mcp": False}}
        deny = round_headless.deny_of(cfg)
        self.assertEqual(deny[:len(BUILT_IN_DENY)], BUILT_IN_DENY)
        self.assertEqual(deny[len(BUILT_IN_DENY):], ["Bash(make deploy:*)"])
        argv = round_headless.command(self.lane(), [], {"model": None, "effort": None}, 1.0, "s.json", None, (), deny, None)
        self.assertIn("--strict-mcp-config", argv)  # no argument and no setting switches it off
        for bad in ("-x", "", 3):
            with self.assertRaises(rnd.RoundError):
                round_headless.deny_of({"headless": {"disallowed_tools": [bad]}})
        with self.assertRaises(rnd.RoundError):
            round_headless.deny_of({"headless": {"disallowed_tools": "WebFetch"}})

    def test_a_bad_mcp_config_is_refused_and_nothing_is_started(self):
        folder = os.path.join(self.lane()["work_dir"], "headless")
        bad = {"missing": None, "not json": "{not json", "not an object": "[1, 2]", "empty": ""}
        for what, text in bad.items():
            path = os.path.join(self.tmp, "mcp-bad.json")
            if text is None:
                if os.path.exists(path):
                    os.remove(path)
            else:
                with open(path, "w") as f:
                    f.write(text)
            for extra in ((), ("--write",)):
                code, out, err = self.go_cfg('[headless]\nmcp_config = "%s"\n' % path, *extra)
                self.assertEqual(code, 2, (what, extra, out, err))
                self.assertIn("mcp_config", err)
        code, out, err = self.go_cfg('[headless]\nmcp_config = "mcp-relative.json"\n', "--write")
        self.assertEqual(code, 2, out + err)
        self.assertEqual(self.calls(), [])
        self.assertFalse(os.path.exists(folder))
        self.assertFalse(os.path.exists(os.path.join(self.lane()["work_dir"], "guard-settings.json")))
        self.assertEqual([e["kind"] for e in self.lane().get("events") or []], [])

    def test_the_preview_and_the_launch_event_say_which_mcp_file_and_how_many_deny_rules(self):
        code, out, err = self.go("--max-budget-usd", "2")
        self.assertEqual(code, 0, out + err)
        self.assertIn("  MCP      none: --strict-mcp-config, no server loads", out)
        self.assertIn("  deny     %d built-in rule(s) + 0 from round.toml [headless] disallowed_tools" % len(BUILT_IN_DENY), out)
        mcp = os.path.join(self.tmp, "mcp.json")
        with open(mcp, "w") as f:
            f.write("{}")
        body = '[headless]\nmcp_config = "%s"\ndisallowed_tools = ["Bash(a:*)", "Bash(b:*)"]\n' % mcp
        code, out, err = self.go_cfg(body)
        self.assertEqual(code, 0, out + err)
        self.assertIn("  MCP      %s (round.toml [headless] mcp_config), --strict-mcp-config" % mcp, out)
        self.assertIn("%d built-in rule(s) + 2 from round.toml" % len(BUILT_IN_DENY), out)
        self.assertEqual(self.go_cfg(body, "--write")[0], 0)
        start = [e for e in self.lane()["events"] if e["kind"] == "headless-start"][0]
        self.assertEqual((start["mcp_config"], start["deny_builtin"], start["deny_extra"], start["strict_mcp"]),
                         (mcp, len(BUILT_IN_DENY), 2, True))
        self.assertEqual(self.go("--max-budget-usd", "2", "--write")[0], 0)
        start = [e for e in self.lane()["events"] if e["kind"] == "headless-start"][-1]
        self.assertEqual((start["mcp_config"], start["deny_extra"]), (None, 0))

    def test_headless_that_is_not_a_table_is_a_round_error_and_nothing_is_started(self):  # R7
        import round_headless
        for bad in (5, "x", [1], True, 0, False, "", []):
            cfg = {"headless": bad}
            for fn in (round_headless.allowed_of, round_headless.deny_of, round_headless.mcp_of):
                with self.assertRaises(rnd.RoundError, msg=(fn.__name__, bad)) as cm:
                    fn(cfg)
                self.assertIn("[headless]", str(cm.exception))
        self.assertEqual(round_headless.allowed_of({"headless": {}}), DEFAULTS)  # a table (even empty) and no table are fine
        self.assertEqual(round_headless.allowed_of({}), DEFAULTS)
        self.assertIsNone(round_headless.mcp_of(None))
        for extra in ((), ("--write",)):
            code, out, err = self.go_cfg("headless = 5\n", *extra)
            self.assertEqual(code, 2, (extra, out, err))
            self.assertIn("[headless]", err)
            self.assertNotIn("Traceback", err)
        self.assertEqual(self.calls(), [])
        self.assertFalse(os.path.exists(os.path.join(self.lane()["work_dir"], "headless")))

    def test_an_allow_rule_that_is_also_denied_is_marked_in_the_preview_and_the_command_is_unchanged(self):  # R6
        body = ('[headless]\nallowed_tools = ["Bash(go test:*)", "Bash(curl:*)", "WebFetch", "Bash(make deploy:*)"]\n'
                'disallowed_tools = ["Bash(make deploy:*)"]\n')
        code, out, err = self.go_cfg(body)
        self.assertEqual(code, 0, out + err)
        allow = [x for x in out.splitlines() if x.startswith("  allow ")]
        self.assertEqual(len(allow), 1, out)
        self.assertIn("allow    4 built-in read-only rule(s) and 4 from round.toml", allow[0])
        self.assertIn("Bash(go test:*),", allow[0])  # a rule that is only allowed carries no note
        self.assertNotIn("Bash(go test:*) (also denied", allow[0])
        for rule in ("Bash(curl:*)", "WebFetch", "Bash(make deploy:*)"):
            self.assertIn("%s (also denied: no effect)" % rule, allow[0])
        self.assertEqual(self.go_cfg(body, "--write")[0], 0)
        groups = self.argv_groups(self.calls()[-1]["argv"])[0]
        self.assertEqual(groups["--allowedTools"], ["Bash(go test:*)", "Bash(curl:*)", "WebFetch", "Bash(make deploy:*)"] + DEFAULTS)
        self.assertEqual(groups["--disallowedTools"], BUILT_IN_DENY + ["Bash(make deploy:*)"])  # both lists stay as written
        code, out, err = self.go_cfg('[headless]\nallowed_tools = ["Bash(go test:*)"]\n')
        self.assertNotIn("also denied", out)

    def test_an_allow_rule_narrower_than_a_deny_prefix_is_marked_and_a_wider_or_unrelated_one_is_not(self):  # F5
        deny = ("WebFetch", "Bash(curl:*)", "Bash(env)", "Bash(rm -rf /:*)")
        covered = {"Bash(curl https://x:*)": "Bash(curl:*)", "Bash(curl)": "Bash(curl:*)", "Bash(curl -s https://x)": "Bash(curl:*)",
                   "WebFetch(domain:example.com)": "WebFetch"}
        free = ["Bash(curlx:*)", "Bash(go test:*)", "Bash(curl)x", "Bash(env FOO=1:*)", "Read(curl:*)", "Bash", "Bash(rm -rf /tmpx:*)",
                "Bash(c:*)", "Bash(rm -rf /tmp/x:*)"]  # the last: not claimed, whether a prefix ending in "/" runs on is claude's
        for rule, d in covered.items():
            self.assertEqual(round_headless.denied_by(rule, deny), d, rule)
        for rule in free:
            self.assertIsNone(round_headless.denied_by(rule, deny), rule)
        self.assertEqual(round_headless.denied_by("Bash(curl:*)", deny), "Bash(curl:*)")
        lines = round_headless.permission_lines({}, "default", list(covered) + free + ["Bash(curl:*)"], deny)
        self.assertEqual(len(lines), 1)
        for rule, d in covered.items():
            self.assertIn("%s (covered by deny %s: no effect)" % (rule, d), lines[0])
        self.assertIn("Bash(curl:*) (also denied: no effect)", lines[0])
        for rule in free:
            self.assertNotIn("%s (" % rule, lines[0])
        # through the launch preview, with the built-in deny list; the command line carries the rules as written
        body = '[headless]\nallowed_tools = ["Bash(go test:*)", "Bash(curl https://x:*)"]\n'
        code, out, err = self.go_cfg(body)
        self.assertEqual(code, 0, out + err)
        allow = [x for x in out.splitlines() if x.startswith("  allow ")]
        self.assertIn("Bash(curl https://x:*) (covered by deny Bash(curl:*): no effect)", allow[0])
        self.assertNotIn("Bash(go test:*) (", allow[0])
        self.assertEqual(self.go_cfg(body, "--write")[0], 0)
        groups = self.argv_groups(self.calls()[-1]["argv"])[0]
        self.assertEqual(groups["--allowedTools"], ["Bash(go test:*)", "Bash(curl https://x:*)"] + DEFAULTS)

    # ---- O14 (PAIR12 wisoallow I3): read-only allow rules by default ----

    def test_the_default_allow_list_is_read_only_git_and_sits_next_to_deny(self):
        import round_headless
        self.assertEqual(list(round_headless.DEFAULT_ALLOW), DEFAULTS)
        for x in DEFAULTS:  # nothing that writes, pushes or reaches the network; none is denied by the built-in list
            self.assertTrue(x.startswith("Bash(git ") and x.endswith(":*)"), x)
            self.assertIsNone(round_headless.denied_by(x, round_headless.DENY), x)
            self.assertNotIn(x.strip(), round_headless.BROAD_RULES)
            for word in ("push", "fetch", "pull", "clone", "remote", "commit", "reset", "checkout", "rm "):
                self.assertNotIn(word, x)

    def test_no_default_reads_a_file_outside_the_repository(self):
        # wisoallowrev F2: inside a repository `git diff FILE-OUTSIDE /dev/null` (and `git diff --no-index`) prints any file
        # this user can read; the guard judges writes, not reads, so an allow rule for it would skip claude's only check
        import round_headless
        for x in round_headless.DEFAULT_ALLOW:
            self.assertFalse(x.startswith(("Bash(git diff", "Bash(cat", "Bash(git grep --no-index")), x)

    def test_owner_rules_come_first_and_a_default_the_owner_also_lists_appears_once(self):
        import round_headless
        got = round_headless.allowed_of({"headless": {"allowed_tools": ["Bash(git log:*)", "Bash(go test:*)"]}})
        self.assertEqual(got, ["Bash(git log:*)", "Bash(go test:*)"] + [x for x in DEFAULTS if x != "Bash(git log:*)"])
        lines = round_headless.permission_lines({}, "acceptEdits", got, owner=["Bash(git log:*)", "Bash(go test:*)"])
        self.assertEqual(len(lines), 1, lines)  # an owner rule: no warning
        self.assertIn("3 built-in read-only rule(s) and 2 from round.toml [headless] allowed_tools", lines[0])

    def test_a_default_covered_by_a_deny_rule_is_marked_and_still_passed_as_written(self):
        import round_headless
        deny = round_headless.deny_of({"headless": {"disallowed_tools": ["Bash(git log:*)", "Bash(git apply --check:*)"]}})
        lines = round_headless.permission_lines({}, "default", round_headless.allowed_of({}), deny)
        allow = [x for x in lines if x.startswith("  allow ")]
        self.assertEqual(len(allow), 1, lines)
        self.assertIn("Bash(git log:*) (default; also denied: no effect)", allow[0])
        self.assertIn("Bash(git apply --check:*) (default; also denied: no effect)", allow[0])
        self.assertIn("Bash(git status:*),", allow[0])
        self.assertIn("WARNING  permission mode default and no allow rule", "\n".join(lines))
        lines = round_headless.permission_lines({}, "default", round_headless.allowed_of({}), list(deny) + ["Bash(git:*)"])
        self.assertIn("Bash(git status:*) (default; covered by deny Bash(git:*): no effect)", lines[0])
        body = '[headless]\ndisallowed_tools = ["Bash(git show:*)"]\n'
        code, out, err = self.go_cfg(body)
        self.assertEqual(code, 0, out + err)
        self.assertIn("Bash(git show:*) (default; also denied: no effect)", out)
        self.assertEqual(self.go_cfg(body, "--write")[0], 0)
        groups = self.argv_groups(self.calls()[-1]["argv"])[0]
        self.assertEqual(groups["--allowedTools"], DEFAULTS)  # deny wins in claude; both lists stay as written
        self.assertEqual(groups["--disallowedTools"], BUILT_IN_DENY + ["Bash(git show:*)"])

    def test_auto_mode_with_only_the_defaults_has_no_warning(self):
        import round_headless
        lines = round_headless.permission_lines({}, "auto", round_headless.allowed_of({}))
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith("  allow    4 built-in read-only rule(s)"), lines)

    def test_the_window_launch_is_not_changed(self):
        import round_launch
        cmd = round_launch.window_command(self.lane(), ["/x"], "sonnet", "high", "/s.json")
        for word in ("--strict-mcp-config", "--disallowedTools", "--mcp-config"):
            self.assertNotIn(word, cmd)

    def test_no_result_is_unknown_cost_and_a_failure(self):
        self.behave(silent=True, exit=2)
        code, out, err = self.go("--max-budget-usd", "1", "--write")
        self.assertEqual(code, 1, out + err)
        self.assertIn("UNKNOWN", out)
        h = self.lane()["headless"]
        self.assertEqual((h["unknown_cost_runs"], h["usd"], h["last_exit"]), (1, 0.0, 2))

    def test_a_work_folder_taken_away_during_the_run_does_not_lose_the_run(self):
        """J17: the run's own folder (work_dir: headless output, usage.jsonl, the lock) is moved while claude works,
        for instance by a cleanup. The run still ended, cost money and has to be recorded, not left as a traceback."""
        ln = self.lane()
        moved = ln["work_dir"] + ".moved"
        self.behave(move=[ln["work_dir"], moved])
        code, out, err = self.go("--max-budget-usd", "1", "--write")
        self.assertNotIn("Traceback", out + err)
        h = self.lane()["headless"]
        self.assertEqual((h["runs"], h["usd"]), (1, 0.25), out + err)
        self.assertEqual(code, 0, out + err)
        self.assertIn("0.2500 USD", out)

    def test_a_budget_stop_is_not_ok_and_keeps_the_cost(self):
        self.behave(subtype="error_max_budget_usd", is_error=True, cost=1.01, exit=1)
        code, out, err = self.go("--max-budget-usd", "1", "--write")
        self.assertEqual(code, 1, out + err)
        self.assertIn("error_max_budget_usd", out)
        self.assertEqual(self.lane()["headless"]["usd"], 1.01)

    def test_a_rate_limit_that_exits_zero_is_a_failure_launch_reads_it_from_the_result(self):
        """A real rate limit came as subtype success, is_error true, exit 0 (59 of 551 runs in the replay fixture):
        launch must call it failed (exit 1, NOT OK) while still keeping the cost it reported."""
        self.behave(subtype="success", is_error=True, cost=0.5, exit=0)
        code, out, err = self.go("--max-budget-usd", "1", "--write")
        self.assertEqual(code, 1, out + err)
        self.assertIn("NOT OK", out)
        last = [e for e in self.lane()["events"] if e["kind"] == "headless"][-1]
        self.assertTrue(last["failed"])
        self.assertEqual(self.lane()["headless"]["usd"], 0.5)

    # ---- X2: the run's own processes and temp folder -------------------------------------------------------------
    def pids(self):
        return json.loads(read_text(os.path.join(self.fake, "pids.json")))

    @staticmethod
    def alive(pid):
        try:
            with open("/proc/%d/stat" % pid) as f:
                return f.read().rpartition(")")[2].split()[0] != "Z"
        except OSError:
            return False

    def test_a_run_gets_a_private_tmpdir_and_a_run_marker_and_nothing_is_left(self):
        self.behave(scratch=True)
        code, out, err = self.go("--max-budget-usd", "1", "--write")
        self.assertEqual(code, 0, out + err)
        (call,) = self.calls()
        ln = self.lane()
        folder = os.path.join(ln["work_dir"], "headless")
        self.assertEqual(os.path.dirname(call["tmpdir"]), folder)
        self.assertTrue(call["tmpdir"].endswith(".tmp"))
        self.assertTrue(call["tmux_tmpdir"])
        self.assertTrue(call["run_id"])
        self.assertFalse(os.path.exists(call["tmpdir"]), "the run's own TMPDIR is removed when it ends")
        self.assertEqual(ln["events"][-1]["reaped"]["tmpdir_removed"], True)
        self.assertEqual(os.path.basename(call["tmpdir"])[:-4], os.path.basename(ln["events"][-1]["output"])[:-6])

    def test_reap_ends_a_survivor_that_keeps_starting_children(self):
        import round_headless
        rid = "alpha/respawn-%d" % os.getpid()
        env = dict(os.environ, **{round_headless.RUN_ID_VAR: rid})
        loop = "trap '' TERM; while true; do sleep 300 & sleep 0.3; done"  # ignores TERM; its children ignore it too
        p = subprocess.Popen(["bash", "-c", loop], env=env, start_new_session=True, stdout=subprocess.DEVNULL)
        self.addCleanup(p.wait)
        self.addCleanup(lambda: [os.kill(x, 9) for x, _ in round_headless.marked_processes(rid)])
        self.addCleanup(p.kill)
        time.sleep(0.5)
        tmp = os.path.join(self.tmp, "respawn.tmp")
        os.makedirs(tmp)
        rec = round_headless.reap(rid, tmp, grace=0.5)
        self.assertEqual(round_headless.marked_processes(rid), [], "nothing of the run is left after reap()")
        self.assertEqual(rec["survivors"], [])

    def test_the_callers_tmux_variable_is_not_passed_on(self):
        # with TMUX set a tmux client uses that server's socket and ignores TMUX_TMPDIR: the run would reach the caller's tmux
        with mock.patch.dict(os.environ, {"TMUX": "/nonexistent/sock,1,0", "TMUX_PANE": "%1"}):
            self.behave()
            code, out, err = self.go("--max-budget-usd", "1", "--write")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.calls()[-1]["tmux_env"], [])

    def test_a_claude_that_cannot_start_leaves_no_folder_behind(self):
        import round_launch
        with mock.patch.dict(os.environ, {"PAI_ROUND_CLAUDE": os.path.join(self.tmp, "no-such-claude")}), \
                mock.patch.object(round_launch, "claude_version_gate", return_value=True):  # past the version check: the start fails
            code, out, err = self.go("--max-budget-usd", "1", "--write")
        self.assertNotEqual(code, 0)
        folder = os.path.join(self.lane()["work_dir"], "headless")
        self.assertEqual([f for f in os.listdir(folder) if f.endswith(".tmp")], [])

    def test_children_that_left_the_process_group_and_a_tmux_server_are_reaped(self):
        import shutil
        import round_headless
        deep = mock.patch.object(round_headless, "SOCKET_PATH_MAX", 10)  # whatever TMPDIR is, the socket does not fit
        deep.start()
        self.addCleanup(deep.stop)
        if not shutil.which("tmux"):
            self.skipTest("no tmux")
        self.behave(setsid=True, nohup=True, tmux=True)
        mine = subprocess.Popen(["sleep", "300"], env={k: v for k, v in os.environ.items() if k != "PAI_RUN_ID"})
        self.addCleanup(mine.wait)
        self.addCleanup(mine.kill)  # cleanups run last-in first-out: kill, then wait
        code, out, err = self.go("--max-budget-usd", "1", "--write")
        self.assertEqual(code, 0, out + err)
        ids = self.pids()
        for name, pid in ids.items():
            self.assertFalse(self.alive(pid), "%s (pid %d) is still running" % (name, pid))
        self.assertTrue(self.alive(mine.pid), "a process without the run's marker must not be touched")
        reaped = self.lane()["events"][-1]["reaped"]
        self.assertGreaterEqual(reaped["processes"], 2)  # setsid, nohup; the tmux server is stopped by its socket
        self.assertEqual(reaped["tmux_servers"], 1)
        call = self.calls()[-1]
        self.assertFalse(os.path.exists(call["tmpdir"]))
        # the test folder is too deep for a tmux socket, so the run made a short folder of its own, and removed it
        self.assertNotEqual(call["tmux_tmpdir"], call["tmpdir"])
        self.assertFalse(os.path.exists(call["tmux_tmpdir"]))
        self.assertEqual(reaped["tmux_tmpdir"], call["tmux_tmpdir"])
        self.assertIn("reaped", out)

    def test_a_timeout_also_reaps_what_claude_left_behind(self):
        self.behave(setsid=True, sleep=30)
        code, out, err = self.go("--max-budget-usd", "1", "--timeout", "1", "--write")
        self.assertEqual(code, 1, out + err)
        self.assertFalse(self.alive(self.pids()["setsid"]))
        self.assertGreaterEqual(self.lane()["events"][-1]["reaped"]["processes"], 1)

    # ---- X3: a timeout or an interrupt ends the run in two steps and leaves a partial report -------------------------
    def timed_out(self, grace, **b):
        self.behave(sleep=60, write="wip.txt", err="reading the code", setsid=True, **b)
        cp = os.path.join(self.lane()["handoff_dir"], "cp-0001")
        os.makedirs(cp, exist_ok=True)
        t0 = time.time()
        code, out, err = self.go("--max-budget-usd", "1", "--timeout", "1", "--grace", str(grace), "--write")
        return code, out + err, time.time() - t0

    def partial_of(self):
        ev = self.lane()["events"][-1]
        self.assertTrue(ev.get("partial"), ev)
        self.assertTrue(os.path.isfile(ev["partial"]), ev["partial"])
        self.assertTrue(ev["partial"].endswith(".partial.md"))
        self.assertEqual(os.path.dirname(ev["partial"]), os.path.dirname(ev["output"]))
        self.assertEqual(os.path.basename(ev["partial"])[:-len(".partial.md")], os.path.basename(ev["output"])[:-len(".jsonl")])
        return ev, read_text(ev["partial"])

    def test_a_claude_that_obeys_term_ends_at_once_and_leaves_a_partial_report(self):
        code, text, took = self.timed_out(20, note_term=True)
        self.assertTrue(os.path.exists(os.path.join(self.fake, "got-term")), "claude was sent SIGTERM first")
        self.assertEqual(code, 1, text)
        self.assertLess(took, 12, "SIGTERM ended claude; the 20 s grace must not be waited out")
        ev, md = self.partial_of()
        self.assertEqual((ev["stopped"], ev["stop_signal"]), ("timeout after 1s", "SIGTERM"))
        for want in ("timeout after 1s", "SIGTERM", "wip.txt", "git status --porcelain", "git diff --stat", "cp-0001",
                     "reading the code", "sleep 300", "reaped"):
            self.assertIn(want, md)
        self.assertIn(rnd.load_round(self.file)["base_sha"][:12], md)
        self.assertIn("partial", text)

    def test_a_claude_that_ignores_term_is_killed_after_the_grace(self):
        code, text, took = self.timed_out(2, ignore_term=True)
        self.assertEqual(code, 1, text)
        self.assertGreaterEqual(took, 3, "the run is timed out at 1 s and given 2 s more")
        self.assertLess(took, 15)
        ev, md = self.partial_of()
        self.assertEqual(ev["stop_signal"], "SIGKILL")
        self.assertIn("SIGKILL", md)

    def test_an_interrupt_leaves_a_partial_report_too_and_a_normal_end_does_not(self):
        self.behave()
        self.assertEqual(self.go("--max-budget-usd", "1", "--write")[0], 0)
        self.assertFalse([f for f in os.listdir(os.path.join(self.lane()["work_dir"], "headless")) if "partial" in f])
        self.assertNotIn("partial", self.lane()["events"][-1])
        self.behave(exit=3)  # a failure of claude's own is not a timeout or an interrupt
        self.assertEqual(self.go("--max-budget-usd", "1", "--write")[0], 1)
        self.assertFalse([f for f in os.listdir(os.path.join(self.lane()["work_dir"], "headless")) if "partial" in f])

    def test_terminating_the_command_leaves_a_partial_report(self):
        import signal
        self.behave(sleep=60, write="wip.txt")
        p = subprocess.Popen([sys.executable, "-B", rnd.__file__, "launch", "alpha", "--round-file", self.file, "--headless",
                              "--max-budget-usd", "1", "--write"], env=dict(os.environ), stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        self.addCleanup(p.kill)
        deadline = time.time() + 20
        while time.time() < deadline and not self.calls():
            time.sleep(0.05)
        self.assertTrue(self.calls(), "claude did not start")
        time.sleep(0.5)
        p.send_signal(signal.SIGTERM)
        p.wait(timeout=45)
        ev, md = self.partial_of()
        self.assertEqual(ev["stopped"], "interrupted")
        self.assertIn("interrupted", md)

    # ---- review of the headless run (pai-hx-run): gaps M9, M17, R6, R7, R8 -----------------------------------------------
    def marked_sleeper(self, run_id):
        """A `sleep 300` that carries PAI_RUN_ID=run_id; the test records its pid and kills it itself."""
        p = subprocess.Popen(["sleep", "300"], env=dict(os.environ, PAI_RUN_ID=run_id), start_new_session=True)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        return p

    def test_a_process_of_another_run_is_not_touched(self):  # M9: the worst thing a reaper can do
        import round_headless
        # the pid in the id: two test runs at the same time on one machine (verify groups, two lanes) must not reap
        # each other's sleepers, which a fixed id let them do
        rid = "alpha/20261207T000000Z-%d" % os.getpid()
        mine = self.marked_sleeper(rid)
        others = [self.marked_sleeper(x) for x in (
            rid + "x",                      # the same name, longer
            rid[:-1],                       # the same name, shorter (a prefix of it)
            "beta/" + rid.split("/", 1)[1], # another lane, same time
        )]
        time.sleep(0.3)
        tmp = os.path.join(self.tmp, "m9.tmp")
        os.makedirs(tmp)
        self.assertEqual([pid for pid, _ in round_headless.marked_processes(rid)], [mine.pid])
        rec = round_headless.reap(rid, tmp, grace=0.5)
        self.assertEqual([x["pid"] for x in rec["ended"]], [mine.pid])
        self.assertEqual(mine.wait(timeout=10), -15)  # ended by SIGTERM
        for o in others:
            self.assertIsNone(o.poll(), "pid %d carries another run's marker and must keep running" % o.pid)
            self.assertTrue(self.alive(o.pid))

    def test_a_tmpdir_that_cannot_be_removed_is_not_said_to_be_removed(self):  # M17
        import round_headless
        if os.geteuid() == 0:
            self.skipTest("root can remove a read-only folder")
        tmp = os.path.join(self.tmp, "m17.tmp")
        stuck = os.path.join(tmp, "stuck")
        os.makedirs(stuck)
        with open(os.path.join(stuck, "f"), "w") as f:
            f.write("x")
        os.chmod(stuck, 0o500)  # a file in a folder one may not write to cannot be unlinked
        self.addCleanup(lambda: os.path.exists(stuck) and os.chmod(stuck, 0o700))
        rec = round_headless.reap("alpha/m17-%d" % os.getpid(), tmp, grace=0.5)
        self.assertIs(rec["tmpdir_removed"], False)
        self.assertTrue(os.path.exists(tmp))
        os.chmod(stuck, 0o700)
        rec = round_headless.reap("alpha/m17-%d" % os.getpid(), tmp, grace=0.5)
        self.assertIs(rec["tmpdir_removed"], True)  # and the same call says True when it is gone
        self.assertFalse(os.path.exists(tmp))

    def test_a_partial_report_and_the_record_list_at_most_fifty_processes(self):  # R6
        import round_headless
        ended = [{"pid": 1000 + i, "cmd": "p%03d " % i + "x" * 300} for i in range(120)]
        ended[0]["cmd"] = ended[0]["cmd"][:200]
        reaped = {"processes": 120, "tmux_servers": 0, "tmpdir_removed": True, "ended": ended}
        ln = {"name": "alpha", "worktree": self.tmp, "handoff_dir": ""}
        path = os.path.join(self.tmp, "x.partial.md")
        round_headless.write_partial({"base_sha": "0" * 40}, ln, path, "timeout after 1s", 1.0, "SIGTERM",
                                     os.path.join(self.tmp, "no.err"), reaped, 5)
        text = read_text(path)
        listed = [l for l in text.splitlines() if l.startswith("- pid ")]
        self.assertEqual(len(listed), 50)
        self.assertEqual(round_headless.MAX_LISTED, 50)
        self.assertIn("- …and 70 more", text.splitlines())
        self.assertIn("120 process(es)", text)  # the count stays whole
        self.assertNotIn("p050 ", text)  # the 51st is not named

    def test_the_run_record_lists_few_and_counts_the_rest(self):  # R6, through a real run; the command line stays at 200
        import round_headless
        if not self.behave_spawns_children():
            self.skipTest("needs sleep")
        with mock.patch.object(round_headless, "MAX_LISTED", 1):
            self.behave(setsid=True, nohup=True)
            code, out, err = self.go("--max-budget-usd", "1", "--write")
        self.assertEqual(code, 0, out + err)
        ev = self.lane()["events"][-1]
        self.assertEqual(ev["reaped"]["processes"], 2)
        self.assertEqual(len(ev["reaped_ended"]), 1)
        self.assertEqual(ev["reaped_ended_more"], 1)
        self.assertLessEqual(len(ev["reaped_ended"][0]["cmd"]), 200)

    @staticmethod
    def behave_spawns_children():
        import shutil
        return bool(shutil.which("sleep") and shutil.which("nohup"))

    def test_the_commands_of_the_partial_report_are_cut_at_200_characters(self):  # R6: unchanged
        import round_headless
        p = subprocess.Popen(["bash", "-c", "exec -a x%s sleep 300" % ("y" * 300)], start_new_session=True,
                             env=dict(os.environ, PAI_RUN_ID="alpha/cut-%d" % os.getpid()))
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        time.sleep(0.5)
        tmp = os.path.join(self.tmp, "cut.tmp")
        os.makedirs(tmp)
        rec = round_headless.reap("alpha/cut-%d" % os.getpid(), tmp, grace=0.5)
        self.assertEqual([len(x["cmd"]) for x in rec["ended"]], [200])

    def test_a_further_interrupt_at_any_point_of_terminate_still_ends_claude(self):  # R7
        import round_headless
        for where in ("sigterm", "wait-loop", "reap-leader"):
            with self.subTest(interrupted_in=where):
                p = subprocess.Popen(["bash", "-c", "trap '' TERM; sleep 300 & wait"], start_new_session=True)
                self.addCleanup(p.wait)
                self.addCleanup(lambda p=p: round_headless._kill_group(p.pid))
                time.sleep(0.3)
                real_killpg, real_poll, real_wait = os.killpg, p.poll, p.wait
                state = {"n": 0}

                def killpg(pgid, sig):
                    if where == "sigterm" and sig == signal.SIGTERM:
                        raise KeyboardInterrupt
                    return real_killpg(pgid, sig)

                def wait(*a, **k):
                    state["n"] += 1
                    if where == "reap-leader" and state["n"] == 1:
                        raise KeyboardInterrupt
                    return real_wait(*a, **k)

                def poll():
                    if where == "wait-loop":
                        raise KeyboardInterrupt
                    return real_poll()
                with mock.patch.object(os, "killpg", killpg), mock.patch.object(p, "poll", poll), mock.patch.object(p, "wait", wait):
                    try:
                        used = round_headless.terminate(p, 0.5)  # must return, not raise
                    except KeyboardInterrupt:
                        round_headless._kill_group(p.pid)
                        self.fail("terminate() let the interrupt out with claude still running")
                self.assertEqual(used, "SIGKILL")
                self.assertIsNotNone(real_poll())
                end = time.time() + 5
                while time.time() < end and round_headless.group_alive(p.pid):  # a killed child is a zombie for a moment
                    time.sleep(0.05)
                self.assertFalse(round_headless.group_alive(p.pid), "claude's group is gone")

    def test_an_interrupt_during_the_end_of_a_run_is_retried_by_launch_until_claude_is_gone(self):  # run review R4
        # R7 above covers the interrupts inside terminate(); this one covers the loop around it in launch(): a SIGTERM
        # or HUP that lands while terminate() is not yet doing anything must send launch() round again, not out of
        # launch() with claude running, no partial report and no record.
        import round_headless
        real, seen = round_headless.terminate, {"calls": 0, "procs": []}

        def flaky(p, grace):
            seen["calls"] += 1
            seen["procs"].append(p)
            if seen["calls"] <= 2:
                raise KeyboardInterrupt
            return real(p, grace)
        self.behave(sleep=60, write="wip.txt")
        with mock.patch.object(round_headless, "terminate", flaky):
            try:
                code, out, err = self.go("--max-budget-usd", "1", "--timeout", "1", "--grace", "2", "--write")
            except KeyboardInterrupt:
                self.fail("launch() let the interrupt out of the end-of-run loop")
            finally:
                for p in seen["procs"]:
                    round_headless._kill_group(p.pid)  # only ever this test's own claude, by its exact pid
        self.assertEqual(seen["calls"], 3, "launch() went round the loop until terminate() finished")
        self.assertEqual(code, 1, out + err)
        ev, md = self.partial_of()
        self.assertEqual(ev["stopped"], "timeout after 1s")
        self.assertIn(ev["stop_signal"], ("SIGTERM", "SIGKILL"))
        self.assertFalse(round_headless.group_alive(seen["procs"][0].pid), "claude's group is gone")
        self.assertEqual(ev["reaped"]["tmpdir_removed"], True)

    def test_the_callers_term_and_hup_handlers_come_back_whatever_happens_in_the_cleanup(self):  # R7
        import round_headless
        before = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP)}
        self.behave(sleep=60)
        with mock.patch.object(round_headless, "reap", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self.go("--max-budget-usd", "1", "--timeout", "1", "--write")
        after = {s: signal.getsignal(s) for s in before}
        self.assertEqual(after, before)
        self.assertNotEqual(after[signal.SIGTERM], signal.SIG_IGN)

    def test_git_in_the_worktree_does_not_run_its_fsmonitor_program(self):  # R8: core.fsmonitor and core.hooksPath only; a clean filter named in the config still runs (see git_text)
        import shutil
        import round_headless
        if not shutil.which("git"):
            self.skipTest("no git")
        wt = os.path.join(self.tmp, "wt-r8")
        mark = os.path.join(self.tmp, "fsmonitor-ran")
        os.makedirs(os.path.join(wt, ".githooks"))
        script = os.path.join(self.tmp, "fsm.sh")
        with open(script, "w") as f:
            f.write("#!/bin/sh\ntouch %s\nexit 0\n" % mark)
        os.chmod(script, 0o755)
        env = dict(os.environ, **{k: v for k, v in __import__("helpers").hermetic_env().items()})
        for args in (["init", "-q", wt], ["-C", wt, "config", "core.fsmonitor", script],
                     ["-C", wt, "config", "core.hooksPath", os.path.join(wt, ".githooks")]):
            subprocess.run(["git"] + args, check=True, env=env)
        with open(os.path.join(wt, "new.txt"), "w") as f:
            f.write("x\n")
        calls = []
        real = subprocess.run

        def spy(argv, *a, **k):
            calls.append(list(argv))
            return real(argv, *a, **k)
        with mock.patch.object(subprocess, "run", spy), mock.patch.dict(os.environ, {k: v for k, v in env.items()}):
            out = round_headless.git_text(wt, "status", "--porcelain")
        self.assertIn("new.txt", out)
        self.assertFalse(os.path.exists(mark), "git ran the core.fsmonitor program of the worktree's config")
        (argv,) = calls
        self.assertEqual(argv[:6], ["git", "-c", "core.fsmonitor=", "-c", "core.hooksPath=/dev/null", "-C"])

    def test_grace_is_a_headless_option_and_must_not_be_negative(self):
        code, out, err = self.go("--max-budget-usd", "1", "--grace", "-1")
        self.assertEqual(code, 2, out + err)
        code, out, err = self.run_round("launch", "alpha", "--round-file", self.file, "--grace", "5")
        self.assertEqual(code, 2, out + err)
        self.assertIn("--headless", err)

    def test_a_timeout_kills_the_run(self):
        self.behave(sleep=30)
        code, out, err = self.go("--max-budget-usd", "1", "--timeout", "1", "--write")
        self.assertEqual(code, 1, out + err)
        self.assertIn("timeout after 1s", out)

    def test_terminating_the_command_ends_claude_too(self):
        import signal
        import subprocess
        import time
        self.behave(sleep=30)
        env = dict(os.environ)
        p = subprocess.Popen([sys.executable, "-B", rnd.__file__, "launch", "alpha", "--round-file", self.file, "--headless",
                              "--max-budget-usd", "1", "--write"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(p.kill)
        import round_headless
        deadline = time.time() + 20
        while time.time() < deadline and not self.calls():
            time.sleep(0.05)
        self.assertTrue(self.calls(), "claude did not start")
        p.send_signal(signal.SIGTERM)
        p.wait(timeout=15)  # raises (a failure) when the command does not end within 15 s of SIGTERM
        self.assertFalse(round_headless.running(self.lane()))
        h = self.lane()["headless"]
        self.assertEqual((h["unknown_cost_runs"], p.returncode), (1, 1))

    def test_changed_prompt_no_guard_and_a_second_run_are_refused(self):
        code, out, err = self.go("--max-budget-usd", "1", "--no-guard", "--write")
        self.assertEqual(code, 1, out + err)
        import round_headless
        held = round_headless.lock(self.lane())
        try:
            code, out, err = self.go("--max-budget-usd", "1", "--write")
            self.assertEqual(code, 1, out + err)
            self.assertIn("already going", out)
        finally:
            held.close()
        with open(self.lane()["prompt_file"], "a") as f:
            f.write("changed\n")
        code, out, err = self.go("--max-budget-usd", "1", "--write")
        self.assertEqual(code, 1, out + err)
        self.assertIn("changed since", err)
        self.assertEqual(self.calls(), [])

    def test_the_budget_may_come_from_round_toml_and_a_codex_lane_is_refused(self):
        cfg = os.path.join(self.tmp, "round.toml")
        with open(cfg, "w") as f:
            f.write("[headless]\nmax_budget_usd = 3\n")
        code, out, err = self.run_round("--config", cfg, "launch", "alpha", "--round-file", self.file, "--headless")
        self.assertEqual(code, 0, out + err)
        self.assertIn("round.toml [headless]", out)
        code, out, err = self.go("--max-budget-usd", "1", lane="beta")
        self.assertEqual(code, 2, out + err)
        self.assertIn("claude only", err)

    def test_headless_flags_without_headless_are_refused(self):
        code, out, err = self.run_round("launch", "alpha", "--round-file", self.file, "--max-budget-usd", "1")
        self.assertEqual(code, 2, out + err)
        self.assertIn("--headless", err)

    def test_status_says_a_headless_run_happened(self):
        import round_status
        self.assertEqual(self.go("--max-budget-usd", "1", "--write")[0], 0)
        r = rnd.load_round(self.file)
        rows = round_status.status(r)
        text = round_status.render(r, rows)
        self.assertIn("headless: 1 run(s), 0.2500 USD, last exit 0", text)

    # ---- --detach (PAIR3-20261208 hlwait, O7a): the same run in a session of its own ---------------------------------------
    def detached(self, *extra):
        """`launch --headless --detach --write`; returns (code, out, err, pid or None). A pid is ended by the test's cleanup."""
        import re
        code, out, err = self.go("--max-budget-usd", "1", "--detach", "--write", *extra)
        m = re.search(r"detached pid (\d+)", out)
        if m:
            self.addCleanup(self.end_pid, int(m.group(1)))
        return code, out, err, int(m.group(1)) if m else None

    def end_pid(self, pid):
        """By pid only: TERM, then wait until it is gone and reaped (it is our child while this process lives)."""
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        deadline = time.time() + 60
        while time.time() < deadline and os.path.exists("/proc/%d" % pid):
            try:
                os.waitpid(pid, os.WNOHANG)
            except ChildProcessError:
                pass
            time.sleep(0.05)

    def until_over(self, timeout=60):
        import round_headless
        deadline = time.time() + timeout
        while time.time() < deadline and round_headless.running(self.lane()):
            time.sleep(0.05)
        self.assertFalse(round_headless.running(self.lane()), "the background run did not end")

    def stray_logs(self):
        folder = os.path.join(self.lane()["work_dir"], "headless")
        return [f for f in os.listdir(folder) if f.endswith(".detach.log")] if os.path.isdir(folder) else []

    def test_detach_returns_at_once_and_the_run_goes_on_to_record_its_result(self):
        self.behave(sleep=8)
        code, out, err, pid = self.detached()
        self.assertEqual(code, 0, out + err)
        import round_headless
        self.assertTrue(round_headless.running(self.lane()))  # the run is still going: the caller did not wait for it
        deadline = time.time() + 20  # claude is spawned when the command returns; the stand-in logs its call a moment later
        while time.time() < deadline and not self.calls():
            time.sleep(0.02)
        self.assertEqual(len(self.calls()), 1)
        self.assertIn("pai round wait alpha", out)
        beat = json.loads(read_text(round_headless.beat_path(self.lane())))
        self.assertEqual(beat["launcher_pid"], pid)
        self.assertIn(beat["output"], out)
        self.assertIn(".detach.log", out)
        self.until_over()
        ln = self.lane()
        self.assertEqual((ln["headless"]["runs"], ln["headless"]["usd"], ln["headless"]["last_exit"]), (1, 0.25, 0))
        self.assertEqual([e["kind"] for e in ln["events"]], ["headless-start", "headless"])
        self.assertEqual(ln["events"][-1]["reaped"]["tmpdir_removed"], True)
        self.assertEqual(len(self.stray_logs()), 1)
        self.assertIn("exit 0", read_text(os.path.join(ln["work_dir"], "headless", self.stray_logs()[0])))

    def test_the_background_run_has_a_session_of_its_own_and_no_input(self):
        self.behave(sleep=3)
        code, out, err, pid = self.detached()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(os.getsid(pid), pid)  # its own session: no controlling terminal to hang up
        self.assertNotEqual(os.getsid(pid), os.getsid(0))
        self.assertEqual(os.readlink("/proc/%d/fd/0" % pid), os.devnull)

    def test_the_run_goes_on_when_its_caller_gets_hup_and_ends(self):
        self.behave(sleep=3, cost=0.5)
        caller = subprocess.Popen([sys.executable, "-B", rnd.__file__, "launch", "alpha", "--round-file", self.file, "--headless",
                                   "--max-budget-usd", "1", "--detach", "--write"], env=dict(os.environ), stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, start_new_session=True)
        self.addCleanup(caller.kill)
        out, _ = caller.communicate(timeout=60)
        self.assertEqual(caller.returncode, 0, out)
        import re
        pid = int(re.search(r"detached pid (\d+)", out).group(1))
        self.addCleanup(self.end_pid, pid)
        try:
            os.killpg(caller.pid, signal.SIGHUP)  # what a closing terminal does to the caller's session
        except OSError:
            pass
        os.kill(pid, 0)  # the run is still there
        self.until_over()
        ln = self.lane()
        self.assertEqual((ln["headless"]["usd"], ln["headless"]["last_exit"]), (0.5, 0))
        self.assertFalse(ln["events"][-1]["failed"])

    def test_a_detached_run_that_hits_its_timeout_is_ended_reaped_and_leaves_a_partial_report(self):
        self.behave(sleep=30)
        code, out, err, pid = self.detached("--timeout", "1")
        self.assertEqual(code, 0, out + err)
        self.until_over()  # the run's own timeout ended it, reaped, with a partial report: the detached run is the same run
        ev = self.lane()["events"][-1]
        self.assertEqual(ev["stopped"], "timeout after 1s")
        self.assertTrue(os.path.isfile(ev["partial"]))
        self.assertTrue(ev["failed"])

    def test_a_refused_detach_says_why_exits_like_the_foreground_and_leaves_nothing_running(self):
        import round_headless
        import round_pause
        cases = []
        code, out, err = self.run_round("launch", "alpha", "--round-file", self.file, "--headless", "--detach", "--write")  # no budget
        cases.append(("budget", code, out + err))
        held = round_headless.lock(self.lane())  # a run of the lane is going
        try:
            code, out, err, pid = self.detached()
            cases.append(("lock", code, out + err))
        finally:
            held.close()
        with open(self.lane()["prompt_file"], "a") as f:
            f.write("changed\n")
        code, out, err, pid = self.detached()
        cases.append(("prompt", code, out + err))
        self.assertEqual([c[:2] for c in cases], [("budget", 2), ("lock", 1), ("prompt", 1)], cases)
        self.assertIn("budget", cases[0][2])
        self.assertIn("already going", cases[1][2])
        self.assertIn("changed since", cases[2][2])
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.stray_logs(), [])  # the background process ended and its log is not kept
        self.assertFalse(os.path.exists(round_headless.beat_path(self.lane())))
        self.assertFalse(round_headless.running(self.lane()))

    def test_a_paused_round_refuses_a_detach_and_starts_nothing(self):
        self.assertEqual(self.run_round("pause", self.file, "--write")[0], 0)
        code, out, err, pid = self.detached()
        self.assertEqual(code, 1, out + err)
        self.assertIsNone(pid)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.stray_logs(), [])
        self.assertEqual(self.lane().get("events") or [], [])

    def test_a_stale_l2_refuses_a_detach(self):
        l2 = os.path.join(self.lane()["worktree"], "CLAUDE.local.md")
        self.assertTrue(os.path.exists(l2))
        os.remove(l2)  # a missing L2 refuses a start, as a stale one does
        code, out, err, pid = self.detached()
        self.assertIn("L2", out)
        self.assertIsNone(pid)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.stray_logs(), [])
        self.assertEqual(code, 1, out + err)

    def test_detach_is_only_for_headless_write(self):
        for argv in (("--detach",), ("--headless", "--detach", "--max-budget-usd", "1"),
                     ("--detach", "--write"), ("--detach", "--paste-prompt", "--write")):
            code, out, err = self.run_round("launch", "alpha", "--round-file", self.file, *argv)
            self.assertEqual(code, 2, (argv, out, err))
            self.assertIn("--detach", err)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.stray_logs(), [])

    # ---- PAIR6-20261208 roundminor: a detach that gives up, a heartbeat that cannot be written, no folder left ---------------
    def silent_argv(self, behaviour):
        """A background command that never writes a heartbeat. `behaviour`: "term" (notes SIGTERM in a marker file and goes),
        "stubborn" (ignores SIGTERM). Returns (a function for mock.patch, the marker file). The command writes
        `<marker>.ready` once its SIGTERM handling is in place; `wait_for_ready_popen` makes detach's clock start then."""
        marker = os.path.join(self.tmp, "got-term-%s" % behaviour)
        code = ("import os, signal, sys, time\n"
                "if sys.argv[2] == 'term':\n"
                "    def f(*a):\n"
                "        open(sys.argv[1], 'w').close(); os._exit(0)\n"
                "    signal.signal(signal.SIGTERM, f)\n"
                "else:\n"
                "    signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                "open(sys.argv[1] + '.ready', 'w').close()\n"
                "time.sleep(300)\n")
        return (lambda r, a: [sys.executable, "-c", code, marker, behaviour]), marker

    def wait_for_ready_popen(self, marker, seen=None):
        """A stand-in for subprocess.Popen that returns only once the background command has written `<marker>.ready`, so
        DETACH_WAIT counts from a command that is up and not from a loaded machine's slow interpreter start (no wall-clock bet)."""
        real = subprocess.Popen

        def popen(*a, **k):
            p = real(*a, **k)
            if seen is not None:
                seen.append(p)
            deadline = time.time() + 120
            while time.time() < deadline and p.poll() is None and not os.path.exists(marker + ".ready"):  # a command that died has no ready file to wait for
                time.sleep(0.02)
            return p
        return popen

    def test_a_detach_that_does_not_start_in_time_ends_the_background_process_and_says_so(self):
        import round_headless
        argv, marker = self.silent_argv("term")
        with mock.patch.object(round_headless, "detach_argv", argv), mock.patch.object(round_headless, "DETACH_WAIT", 1.5), \
                mock.patch.object(round_headless.subprocess, "Popen", self.wait_for_ready_popen(marker)):
            code, out, err, pid = self.detached()
        self.assertEqual(code, 1, out + err)
        self.assertIsNone(pid)
        self.assertIn("did not start within 1.5 s; it was ended", out)
        self.assertTrue(os.path.exists(marker), "the background process was not sent SIGTERM")  # terminate(), not only kill()
        self.assertEqual(len(self.stray_logs()), 1)  # the log is named in the message and kept
        self.assertEqual(self.calls(), [])

    def test_a_detach_whose_background_process_ignores_sigterm_kills_it(self):
        import round_headless
        argv, marker = self.silent_argv("stubborn")
        seen = []
        spy = self.wait_for_ready_popen(marker, seen)
        with mock.patch.object(round_headless, "detach_argv", argv), mock.patch.object(round_headless, "DETACH_WAIT", 1.5), \
                mock.patch.object(round_headless, "DETACH_KILL_AFTER", 0.5), mock.patch.object(round_headless.subprocess, "Popen", spy):
            code, out, err, pid = self.detached()
        self.assertEqual(code, 1, out + err)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0].returncode, -signal.SIGKILL)
        self.assertFalse(os.path.exists("/proc/%d" % seen[0].pid))

    def test_a_heartbeat_that_cannot_be_written_does_not_make_detach_end_a_run_that_has_started(self):
        import round_headless
        self.behave(sleep=8)
        os.makedirs(round_headless.beat_path(self.lane()))  # write_beat cannot replace a folder: the run goes on without one
        # DETACH_WAIT is generous on purpose: a run that has started is recognised as soon as the grace has passed, so a long wait
        # costs nothing here, and a short one would make a loaded machine's slow start look like "did not start" (the REFUSED side
        # of detach is the test above, with a command that never starts).
        with mock.patch.object(round_headless, "DETACH_WAIT", 60.0), mock.patch.object(round_headless, "DETACH_BEAT_GRACE", 0.3):
            code, out, err, pid = self.detached()
        self.assertEqual(code, 0, out + err)
        self.assertIsNotNone(pid, out)
        self.assertIn("heartbeat  not written", out)
        self.assertTrue(round_headless.running(self.lane()))  # the run was not ended by the caller
        self.until_over()
        self.assertEqual(self.lane()["headless"]["last_exit"], 0)
        self.assertEqual(len(self.calls()), 1)

    def test_a_heartbeat_that_comes_a_little_after_the_start_event_is_waited_for(self):
        """The start event (lock held) is written before claude is spawned, the heartbeat after: a healthy run is not
        reported as "heartbeat not written" because detach looked in between (flaky before: test_round_batch two-lane test)."""
        import round_headless
        self.behave(sleep=4)
        real, t0 = round_headless._beat_of, time.time()
        late = lambda ln: real(ln) if time.time() - t0 > 1.0 else {}  # noqa: E731  the heartbeat shows only after a second
        with mock.patch.object(round_headless, "_beat_of", late), mock.patch.object(round_headless, "DETACH_WAIT", 20.0):
            code, out, err, pid = self.detached()
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("heartbeat  not written", out)
        self.assertIn("  output   ", out)
        self.assertIn("  err      ", out)
        self.assertGreater(time.time() - t0, 1.0)

    def test_a_refused_detach_leaves_no_headless_folder_behind(self):
        folder = os.path.join(self.lane()["work_dir"], "headless")
        self.assertFalse(os.path.exists(folder))
        self.assertEqual(self.run_round("pause", self.file, "--write")[0], 0)
        code, out, err, pid = self.detached()
        self.assertEqual(code, 1, out + err)
        self.assertFalse(os.path.exists(folder), os.listdir(self.lane()["work_dir"]))

    def test_a_refused_detach_keeps_a_headless_folder_that_was_there(self):
        folder = os.path.join(self.lane()["work_dir"], "headless")
        os.makedirs(folder)
        self.assertEqual(self.run_round("pause", self.file, "--write")[0], 0)
        self.detached()
        self.assertTrue(os.path.isdir(folder))


if __name__ == "__main__":
    unittest.main()
