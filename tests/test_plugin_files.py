"""Checks on the plugin's own files: manifests parse, every subagent declares exactly the tools it is
meant to have, the two gated agents state the verdict line the recorder reads, and the hook is wired
to fail closed.

检查插件自己的文件：清单能解析，每个 subagent 声明的工具正好是该有的那几样，两个过闸的 agent 写明了
记录脚本要读的结论行，hook 配成出错即拦。
"""
import json
import os
import re
import sys
import unittest

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(ROOT, "hooks"))
import record_verdict  # noqa: E402

# Least tools per agent. Only implement, docs and tracking may write files; none may spawn agents.
# 每个 agent 的最少工具。只有 implement、docs、tracking 能写文件；谁都不能再派 agent。
TOOLS = {
    "implement": ["Read", "Edit", "Write", "Grep", "Glob", "Bash"],
    "review": ["Read", "Grep", "Glob", "Bash"],
    "verify": ["Read", "Grep", "Glob", "Bash"],
    "fact-check": ["Read", "Grep", "Glob", "Bash"],
    "docs": ["Read", "Edit", "Write", "Grep", "Glob"],
    "summarize": ["Read", "Grep", "Glob"],
    "tracking": ["Read", "Edit", "Write", "Glob"],
}


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as handle:
        return handle.read()


def frontmatter(text):
    match = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not match:
        return {}
    fields = {}
    for line in match.group(1).splitlines():
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    return fields


class Manifests(unittest.TestCase):
    def test_plugin_manifest(self):
        manifest = json.loads(read(".claude-plugin", "plugin.json"))
        self.assertEqual(manifest["name"], "taskgate")
        self.assertRegex(manifest["version"], r"^\d+\.\d+\.\d+$")
        self.assertEqual(manifest["license"], "MIT")

    def test_marketplace_lists_this_plugin_at_the_repository_root(self):
        market = json.loads(read(".claude-plugin", "marketplace.json"))
        self.assertTrue(market["owner"]["name"])
        self.assertEqual([(p["name"], p["source"]) for p in market["plugins"]], [("taskgate", "./")])

    def test_example_configs(self):
        for language in ("go", "typescript"):
            with self.subTest(language=language):
                config = json.loads(read("examples", language, "config.json"))
                self.assertIs(config["gate"]["enabled"], True)
                self.assertTrue(config["checks"])
                for check in config["checks"]:
                    self.assertTrue(check["name"] and check["run"])
                self.assertTrue(read("examples", language, "rules.md").strip())


class Agents(unittest.TestCase):
    def test_there_are_exactly_these_agents(self):
        found = sorted(name[:-3] for name in os.listdir(os.path.join(ROOT, "agents")) if name.endswith(".md"))
        self.assertEqual(found, sorted(TOOLS))

    def test_each_agent_declares_its_name_and_least_tools(self):
        for name, tools in TOOLS.items():
            with self.subTest(agent=name):
                fields = frontmatter(read("agents", name + ".md"))
                self.assertEqual(fields.get("name"), name)
                self.assertTrue(fields.get("description"))
                self.assertEqual([t.strip() for t in fields.get("tools", "").split(",")], tools)

    def test_each_agent_states_its_input_and_output(self):
        for name in TOOLS:
            with self.subTest(agent=name):
                body = read("agents", name + ".md")
                self.assertIn("## Input", body)
                self.assertIn("## Output", body)

    def test_gated_agents_show_a_verdict_line_the_recorder_accepts(self):
        for kind in ("review", "verify"):
            with self.subTest(agent=kind):
                body = read("agents", kind + ".md")
                example = "TASKGATE-VERDICT: %s PASS tree=%s dir=/abs/path/to/repo" % (kind, "0123456789abcdef" * 2 + "01234567")
                self.assertIn("TASKGATE-VERDICT: %s PASS tree=<tree> dir=<dir>" % kind, body)
                self.assertIn("TASKGATE-VERDICT: %s FAIL tree=<tree> dir=<dir>" % kind, body)
                match = record_verdict.VERDICT_LINE.search("report\n\n" + example + "\n")
                self.assertEqual(match.groups(), (kind, "PASS", "0123456789abcdef" * 2 + "01234567", "/abs/path/to/repo"))

    def test_other_agents_never_print_a_verdict_line(self):
        for name in TOOLS:
            if name in ("review", "verify"):
                continue
            with self.subTest(agent=name):
                self.assertIsNone(record_verdict.VERDICT_LINE.search(read("agents", name + ".md")))


class Hooks(unittest.TestCase):
    def setUp(self):
        self.hooks = json.loads(read("hooks", "hooks.json"))["hooks"]

    def test_commit_gate_runs_on_every_bash_call_and_fails_closed(self):
        entry = [e for e in self.hooks["PreToolUse"] if e["matcher"] == "Bash"]
        self.assertEqual(len(entry), 1)
        (hook,) = entry[0]["hooks"]
        self.assertEqual(hook["args"], ["${CLAUDE_PLUGIN_ROOT}/hooks/commit_gate.py"])
        self.assertEqual(hook["onFailure"], "block")
        self.assertNotIn("if", hook)
        self.assertNotIn("async", hook)

    def test_recorder_listens_where_reports_are_delivered(self):
        handback = [e for e in self.hooks["PreToolUse"] if e["matcher"] == "SubagentHandback"]
        stop = self.hooks["SubagentStop"]
        self.assertEqual(len(handback), 1)
        self.assertEqual([e["matcher"] for e in stop], ["^taskgate:(review|verify)$"])
        for entry in handback + stop:
            (hook,) = entry["hooks"]
            self.assertEqual(hook["args"], ["${CLAUDE_PLUGIN_ROOT}/hooks/record_verdict.py"])
            self.assertNotIn("onFailure", hook)


    def test_post_commit_check_cannot_block(self):
        (entry,) = self.hooks["PostToolUse"]
        self.assertEqual(entry["matcher"], "Bash")
        (hook,) = entry["hooks"]
        self.assertEqual(hook["args"], ["${CLAUDE_PLUGIN_ROOT}/hooks/post_commit_check.py"])
        self.assertNotIn("onFailure", hook)


class Skill(unittest.TestCase):
    def test_controller_names_every_agent_and_the_three_sizes(self):
        text = read("skills", "task", "SKILL.md")
        self.assertEqual(frontmatter(text).get("name"), "task")
        for name in TOOLS:
            self.assertIn("taskgate:" + name, text)
        for size in ("small", "medium", "large"):
            self.assertIn(size, text.lower())

    def test_references_exist(self):
        text = read("skills", "task", "SKILL.md")
        for name in re.findall(r"references/([a-z-]+\.md)", text):
            self.assertTrue(os.path.exists(os.path.join(ROOT, "skills", "task", "references", name)), name)


if __name__ == "__main__":
    unittest.main()
