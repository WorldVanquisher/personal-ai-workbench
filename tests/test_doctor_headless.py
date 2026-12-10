"""NIGHT-20261207 S1: `pai doctor` checks the two new [headless] fields of round.toml, mcp_config and disallowed_tools,
with one good and one bad value each. Temporary folders only; nothing starts."""
import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_doctor_strict as base  # noqa: E402


class HeadlessDoctor(base.StrictDoctor):
    def headless(self, body):
        with open(self.paths["round"], "a", encoding="utf-8") as f:
            f.write("\n[headless]\n" + body)

    def test_good_values(self):
        mcp = os.path.join(self.t, "mcp.json")
        Path(mcp).write_text(json.dumps({"mcpServers": {}}))
        self.headless('mcp_config = %s\ndisallowed_tools = ["Bash(make deploy:*)"]\n' % json.dumps(mcp))
        code, out = self.doctor("practice")
        self.assertEqual(code, 0, out)

    def test_bad_disallowed_tools(self):
        self.headless('disallowed_tools = "WebFetch"\n')
        code, out = self.doctor("practice")
        self.assertEqual(code, 1, out)
        self.assertIn("headless.disallowed_tools", out)

    def test_bad_mcp_config_type_and_relative_path(self):
        self.headless('mcp_config = 5\n')
        code, out = self.doctor("practice")
        self.assertEqual(code, 1, out)
        self.assertIn("headless.mcp_config", out)
        self.edit(self.paths["round"], "mcp_config = 5", 'mcp_config = "mcp.json"')
        code, out = self.doctor("practice")
        self.assertEqual(code, 1, out)
        self.assertIn("headless.mcp_config", out)

    def test_an_mcp_file_that_is_missing_or_not_json_is_a_problem(self):
        mcp = os.path.join(self.t, "mcp.json")
        self.headless('mcp_config = %s\n' % json.dumps(mcp))  # json.dumps: a TOML string, also for a Windows path
        code, out = self.doctor("practice")
        self.assertEqual(code, 1, out)
        self.assertIn("[headless] mcp_config %s cannot be read" % mcp, out)  # R4: the file is named, not just the key
        Path(mcp).write_text("{not json")
        code, out = self.doctor("practice")
        self.assertEqual(code, 1, out)
        self.assertIn("not JSON", out)

    def test_an_mcp_file_that_is_json_but_not_an_object_is_a_problem(self):  # R4
        mcp = os.path.join(self.t, "mcp.json")
        self.headless('mcp_config = %s\n' % json.dumps(mcp))  # json.dumps: a TOML string, also for a Windows path
        for text in ("[1]", "5", '"x"', "null"):
            Path(mcp).write_text(text)
            code, out = self.doctor("practice")
            self.assertEqual(code, 1, (text, out))
            self.assertIn("is not a JSON object", out)
            self.assertNotIn("is not JSON", out)
        Path(mcp).write_text("{}")
        self.assertEqual(self.doctor("practice")[0], 0)

    def test_allowed_and_disallowed_tools_get_the_rules_launch_applies(self):  # R3
        for key in ("allowed_tools", "disallowed_tools"):
            for bad in ('"--x"', '""', '"  "', '"-x"'):
                self.headless('%s = [%s]\n' % (key, bad))
                code, out = self.doctor("practice")
                self.assertEqual(code, 1, (key, bad, out))
                self.assertIn("[headless] %s" % key, out)
                self.edit(self.paths["round"], "\n[headless]\n%s = [%s]\n" % (key, bad), "")
        for bad in ("Bash", "Bash(*)", "Bash(:*)", "*", " Bash "):
            self.headless('allowed_tools = ["%s"]\n' % bad)
            code, out = self.doctor("practice")
            self.assertEqual(code, 1, (bad, out))
            self.assertIn("allows every command", out)
            self.assertIn("allowed by default and need no entry: Bash(git apply --check:*), Bash(git status:*)", out)  # O14
            self.edit(self.paths["round"], '\n[headless]\nallowed_tools = ["%s"]\n' % bad, "")
        # the same text is fine as a deny rule: a broad deny is harmless, and launch accepts it
        self.headless('disallowed_tools = ["Bash"]\nallowed_tools = ["Bash(go test:*)", "Read(//a folder/**)"]\n')
        self.assertEqual(self.doctor("practice")[0], 0)

    def test_doctor_and_launch_use_one_rule_list(self):  # R3: the broad rules are copied into doctor; this keeps them equal
        sys.path.insert(0, str(base.ROOT / "swarm"))
        import round_headless
        self.assertEqual(tuple(base.doctor.BROAD_ALLOW_RULES), tuple(round_headless.BROAD_RULES))
        self.assertEqual(tuple(base.doctor.DEFAULT_ALLOW_RULES), tuple(round_headless.DEFAULT_ALLOW))  # O14

    def test_doctor_and_launch_judge_the_shape_of_a_rule_alike(self):  # F4: " -x" included, in both keys, both directions
        sys.path.insert(0, str(base.ROOT / "swarm"))
        import round_headless
        samples = ["Bash(go test:*)", "-x", "--x", " -x", "\t-x", "- x", "", " ", "\n", "x-", "Bash( -x)"]
        for x in samples:
            self.assertEqual(base.doctor._rule_shape_ok(x), round_headless.rule_shape_ok(x), repr(x))
        for key in ("allowed_tools", "disallowed_tools"):
            for x in samples:
                self.headless("%s = [%s]\n" % (key, json.dumps(x)))
                code, out = self.doctor("practice")
                try:
                    round_headless.allowed_of({"headless": {key: [x]}}) if key == "allowed_tools" else \
                        round_headless.deny_of({"headless": {key: [x]}})
                    launch_ok = True
                except round_headless.rnd.RoundError:
                    launch_ok = False
                self.assertEqual(code == 0, launch_ok, (key, x, out))
                self.edit(self.paths["round"], "\n[headless]\n%s = [%s]\n" % (key, json.dumps(x)), "")

    def test_there_is_no_switch_for_strict(self):
        self.headless("strict_mcp_config = false\n")
        code, out = self.doctor("practice")
        self.assertEqual(code, 1, out)
        self.assertIn("headless.strict_mcp_config: unknown field", out)


for _name in [n for n in dir(base.StrictDoctor) if n.startswith("test_")]:
    setattr(HeadlessDoctor, _name, getattr(HeadlessDoctor, _name)) if _name in HeadlessDoctor.__dict__ else setattr(
        HeadlessDoctor, _name, None)  # the base class's own tests run in its module, not twice

if __name__ == "__main__":
    unittest.main()
