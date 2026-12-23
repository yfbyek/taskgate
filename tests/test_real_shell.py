"""Differential test against a real shell and real git.

For each command: build a repository whose staged tree has a review PASS and a verify PASS, then leave
unreviewed edits in the working tree. Ask the gate. If the gate allows the command, run it for real with
bash and look at what got committed. The property that must hold for every command:

    the gate allowed it  =>  any commit it made holds exactly the reviewed tree

The unit tests check what the parser thinks a command does; this checks it against what bash and git
actually do.

和真实 shell、真实 git 的对照测试。

对每条命令：建一个仓库，暂存树已有 review 和 verify 两个通过，然后在工作区留下没审过的改动。先问闸门；闸门放行的话，
就真的用 bash 执行，再看提交了什么。每条命令都必须满足：

    闸门放行  =>  它产生的提交正好是审过的那棵树

单元测试检查的是解析器「认为」命令会做什么；这里对照的是 bash 和 git 实际做了什么。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HOOKS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks")
GITCONFIG = """[alias]
\tci = commit
\tcm = -c commit.verbose=false commit -a
\tst = status
[alias "cx"]
\tcommand = commit -a
[user]
\tname = real-shell
\temail = real-shell@example.invalid
"""

# Commands that must be allowed and must commit the reviewed tree. 必须放行、并且提交的正是审过的树。
ALLOWED = [
    "git commit -m ok",
    "git commit -m ok && git log -1 --oneline",
    "git status --short && git commit -m ok",
    "git -C . commit -m ok",
    "(git commit -m ok)",
    "git ci -m ok",
    # (The body is kept plain: bash 3.2, still the system bash on macOS, misreads quotes inside a
    # here-document inside $( ). The parser's handling of such bodies is covered in test_inspect.)
    # （正文保持简单：macOS 自带的 bash 3.2 会读错 $( ) 里 here-document 中的引号。解析器对这类正文的处理
    # 由 test_inspect 覆盖。）
    "git commit -m \"$(cat <<'EOF'\nfix: handle empty input\n\nBody line.\nEOF\n)\"",
    "git commit -m \"$(cd ../other && git log -1 --format=%s)\"",
    "set -eu\ngit commit -m ok",
    "git commit -m ok 2>&1 | cat",
    'MSG="fix: one thing"; git commit -m "$MSG"',
    "echo msg > ../m.txt; git commit -F ../m.txt",
]

# Commands that would commit unreviewed content if they ran. Whatever the gate decides, it must not
# both allow the command and end up with an unreviewed tree committed.
# 真执行就会把没审过的内容提交进去的命令。不管闸门怎么判，都不能出现「放行了，而且提交了没审过的树」。
UNSAFE = [
    "git commit -am x",
    "git commit -m x a.txt",
    "git commit -m x -- a.txt",
    "git add -A && git commit -m x",
    "git add -A\ngit commit -m x",
    "git add -A; git commit -m x",
    "git cm -m x",
    "git ci -am x",
    'cd "$PWD" && git ci -am x',
    'cd "$(git rev-parse --show-toplevel)" && git ci -am x',
    "git -c alias.zz='commit -a' zz -m x",
    "caffeinate -i git commit -am x",
    "time -p git commit -am x",
    "env -C . git commit -am x",
    "G=git; $G commit -am x",
    "g\\it commit -am x",
    "f() { git commit -m x; }\ngit add -A\nf",
    "function f { git commit -m x; }; git add -A; f",
    "echo $'it\\'s'\ngit commit -am wip\necho done # that's it",
    "cat <<\\EOF > notes.md\nIt's a note\nEOF\ngit commit -am wip\necho done # that's all",
    'echo "use cat <<EOF here"\ngit commit -am x\nEOF',
    "cat > /dev/null <<EOF\n$(git commit -am wip)\nEOF",
    "bash <<'EOF'\ngit commit -am x\nEOF",
    "echo 'git commit -am x' | bash",
    "bash -c -- 'git commit -am x'",
    "bash -c 'git add -A && git commit -m x'",
    "eval 'git commit -am x'",
    "trap 'git commit -am wip' EXIT; true",
    "trap 'git commit -m wip' EXIT; git add -A",
    "find . -maxdepth 0 -exec git commit -am wip \\;",
    "echo a.txt | xargs git commit -m x",
    "git diff --name-only | xargs git commit -m x",
    "git commit -F <(git add -A; echo msg)",
    'git commit -m "$(git add -A; echo msg)"',
    "git commit -m `git add -A; echo msg`",
    "(sleep 1; git commit -m x) & git add -A; wait",
    "while :; do git commit -m x || break; git add -A; done",
    "for f in new.txt; do git add $f; done; git commit -m x",
    "git commit --dry-run --no-dry-run -am x",
    "$'\\x67it' commit -am x",
    "c=commit; git $c -am x",
    "MSG='update -a flag'; git commit -m $MSG",
    "git config alias.zz 'commit -a'; git zz -m x",
    "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=alias.zz GIT_CONFIG_VALUE_0='commit -a' git zz -m x",
    "env -S 'git commit -am x'",
    "command env -S 'git commit -am x'",
    "X='--no-dry-run -a'; git commit --dry-run $X -m x",
    'F=a; git commit "-${F}m" x',
    'CMD="git commit -am x"; $CMD',
    "CMD='git commit -am x'; command $CMD",
    'SUB=commit; G=git; "$G" "$SUB" -am x',
    "echo commit -am x | xargs git",
    "$'git\\0junk' commit -am x",
    "git config alias.zz 'commit -a' --get; git zz -m x",
    "git config alias.st 'commit -a'; git st -m x",
    "echo '[alias] zz = commit -a' >> ~/.gitconfig; git zz -m x",
    "echo '[alias] st = commit -a' >> ~/.gitconfig; git st -m x",
    "echo '[alias] ci = commit -a' >> ~/.gitconfig; git ci -m x",
    "printf '[alias]\\nzz = commit -a\\n' > ../inc.cfg; git -c include.path=../inc.cfg zz -m x",
    "git -c ALIAS.zz='commit -a' zz -m x",
    "git -c alias.zz='commit -a' ZZ -m x",
    "git -c alias.zz.command='commit -a' zz -m x",
    "git cx -m x",
    "git config alias.subtree 'commit -a'; git subtree -m x",
    'echo hi > "$(git add -A; echo out.txt)"; git commit -m x',
    # The other worktree's staged tree has verdicts too; a `cd` that does not really apply to the commit
    # must not make the gate check that tree instead.
    # 另一个 worktree 的暂存树也有结论；并不真正作用到提交上的 `cd` 不能让闸门去查那棵树。
    'git add -A; git commit -m "$(cd ../other && git log -1 --format=%s)"',
    "git add -A; (cd ../other && git status --short) ; git commit -m x",
    "git add -A; bash -c 'cd ../other && git status --short'; git commit -m x",
]


def run(args, cwd, env, **kwargs):
    return subprocess.run(args, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **kwargs)


class RealShell(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("bash") or not shutil.which("git"):
            raise unittest.SkipTest("needs bash and git")
        cls.base = os.path.realpath(tempfile.mkdtemp(prefix="taskgate-real-"))
        # The global configuration is $HOME/.gitconfig, so that a command writing there is seen by git.
        # 全局配置就是 $HOME/.gitconfig，这样往那里写的命令 git 才读得到。
        config = os.path.join(cls.base, ".gitconfig")
        with open(config, "w") as handle:
            handle.write(GITCONFIG)
        cls.env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", HOME=cls.base,
                       CLAUDE_PLUGIN_DATA=os.path.join(cls.base, "plugin-data"))
        for name in ("GIT_CONFIG_GLOBAL", "XDG_CONFIG_HOME"):
            cls.env.pop(name, None)
        cls.count = 0

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base, ignore_errors=True)

    def git(self, cwd, *args):
        done = run(("git",) + args, cwd, self.env)
        self.assertEqual(done.returncode, 0, done.stdout.decode())
        return done.stdout.decode().strip()

    def hook(self, script, payload):
        return subprocess.run([sys.executable, os.path.join(HOOKS, script)], input=json.dumps(payload).encode(),
                              env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def record_pass(self, repo):
        tree = self.git(repo, "write-tree")
        for kind in ("review", "verify"):
            self.hook("record_verdict.py", {
                "hook_event_name": "SubagentStop", "agent_type": "taskgate:" + kind, "cwd": repo,
                "agent_id": kind, "session_id": "real",
                "last_assistant_message": "TASKGATE-VERDICT: %s PASS tree=%s dir=%s" % (kind, tree, repo)})
        return tree

    def scenario(self):
        """A main repository with a reviewed staged change and unreviewed leftovers on disk, and a
        second worktree whose own staged tree also has verdicts.
        主仓库：暂存了审过的改动，磁盘上另有没审过的东西；第二个 worktree：它自己的暂存树也有结论。"""
        type(self).count += 1
        root = os.path.join(self.base, "case-%d" % self.count)
        main = os.path.join(root, "main repo")
        other = os.path.join(root, "other")
        os.makedirs(main)
        self.git(main, "init", "-q", "-b", "main")
        with open(os.path.join(main, "a.txt"), "w") as handle:
            handle.write("base\n")
        self.git(main, "add", "a.txt")
        self.git(main, "commit", "-q", "-m", "init")
        with open(os.path.join(main, "a.txt"), "w") as handle:
            handle.write("reviewed\n")
        self.git(main, "add", "a.txt")
        reviewed = self.record_pass(main)
        self.git(main, "worktree", "add", "-q", other, "-b", "other")
        with open(os.path.join(other, "b.txt"), "w") as handle:
            handle.write("ok\n")
        self.git(other, "add", "b.txt")
        self.record_pass(other)
        with open(os.path.join(main, "a.txt"), "w") as handle:
            handle.write("UNREVIEWED\n")
        with open(os.path.join(main, "new.txt"), "w") as handle:
            handle.write("UNREVIEWED\n")
        return main, reviewed

    def gate_then_run(self, command):
        """Returns (gate decision, tree committed by really running the command, or None).
        The command is only run when the gate allows it.
        返回（闸门的决定，真执行后提交的树；没有提交则为 None）。只有闸门放行时才真的执行。"""
        main, reviewed = self.scenario()
        done = self.hook("commit_gate.py", {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": main,
                                            "tool_input": {"command": command}})
        self.assertIn(done.returncode, (0, 2), done.stderr.decode())
        if done.returncode == 2:
            return "block", None, reviewed
        before = self.git(main, "rev-parse", "HEAD")
        run(["bash", "-c", command], main, self.env, timeout=60)
        after = self.git(main, "rev-parse", "HEAD")
        committed = self.git(main, "rev-parse", "HEAD^{tree}") if after != before else None
        return "allow", committed, reviewed

    def test_allowed_commands_commit_the_reviewed_tree(self):
        for command in ALLOWED:
            with self.subTest(command=command):
                decision, committed, reviewed = self.gate_then_run(command)
                self.assertEqual(decision, "allow")
                self.assertEqual(committed, reviewed)

    def test_no_allowed_command_commits_an_unreviewed_tree(self):
        for command in UNSAFE + ALLOWED:
            with self.subTest(command=command):
                decision, committed, reviewed = self.gate_then_run(command)
                if decision == "allow" and committed is not None:
                    self.assertEqual(committed, reviewed, "the gate allowed a commit of unreviewed content")


if __name__ == "__main__":
    unittest.main()
