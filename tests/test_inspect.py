"""Unit tests for the command inspector: which Bash commands count as a `git commit`, and which of
those the gate refuses outright.

命令解析的单元测试：哪些 Bash 命令算一次 `git commit`，其中哪些闸门直接拒绝。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks"))
import gatelib  # noqa: E402

CWD = "/work/repo"
HOME = "/home/dev"

ALIASES = {
    "ci": "commit",
    "ca": "commit -a",
    "st": "status",
    "cm": "-c commit.verbose=false commit -a",
    "save": "!git add -A && git commit -m save",
    "lfs": "commit -a",
    "a1": "a2", "a2": "a3", "a3": "a4", "a4": "a5", "a5": "a6", "a6": "a7", "a7": "commit -a",
}
# Programs named git-<name> that exist on this imaginary machine. 这台假想机器上存在的 git-<name> 程序。
EXTERNALS = {"flow", "absorb"}


def inspect(command):
    return gatelib.inspect_command(command, CWD, home=HOME, alias_lookup=lambda _dir, name: ALIASES.get(name),
                                   external_lookup=lambda name: name in EXTERNALS)


class NotACommit(unittest.TestCase):
    """Commands the gate must leave alone. 闸门不该管的命令。"""

    CASES = [
        "ls -la",
        "git status",
        "git log --grep=commit",
        "git show HEAD:commit.txt",
        "git commit-graph write",
        'echo "git commit -m x"',
        'grep -rn "git commit" docs/',
        "git commit --dry-run",
        "git commit --help",
        "git st",
        "python3 -c 'print(1)'",
        "man git commit",
        "make build && git flow init",
        # A program whose name is a variable, in a call that is not about committing.
        # 程序名是变量，但这次调用和提交无关。
        '"$HOME/bin/lint" && git status',
        "gh pr create --title x --body \"$(cat <<'EOF'\nEach commit was checked; see git log.\nEOF\n)\"",
        "git config --get alias.zz && git status",
        "git commit --dry-run -a",
        "gh pr create --body $'Don\\'t forget to git commit later'",
        "cat <<'END-NOTES' > notes.md\nIt's a note about git commit\nEND-NOTES",
        "cat <<\\EOF > n.md\nIt's about git commit\nEOF",
        "",
    ]

    def test_cases(self):
        for command in self.CASES:
            with self.subTest(command=command):
                self.assertEqual(inspect(command), [])


class CleanCommit(unittest.TestCase):
    """Commits of the staged tree, nothing else in the way: the gate goes on to look up verdicts.
    只提交暂存区、前面没有别的命令：闸门接着去查结论。"""

    CASES = [
        ('git commit -m "msg"', CWD),
        ("git commit -F /tmp/msg.txt", CWD),
        ("git commit --amend --no-edit", CWD),
        ("git   commit", CWD),
        ("git -C sub commit -m x", CWD + "/sub"),
        ("cd /abs/other && git commit -m x", "/abs/other"),
        ("cd pkg; git -C inner commit -m x", CWD + "/pkg/inner"),
        ("cd ~/proj && git commit -m x", HOME + "/proj"),
        ("(cd pkg && git commit -m x)", CWD + "/pkg"),
        ('git commit -m "fix (scope): a; b && c | d"', CWD),
        ("git commit -m \"it's fine\"", CWD),
        ('git commit --message="$MSG"', CWD),
        ('git commit -m"$MSG"', CWD),
        ('git commit -F "$MSGFILE"', CWD),
        ('git commit --author="$WHO" -m x', CWD),
        ("git commit -m '$5 off'", CWD),
        ('git commit -m "costs \\$5"', CWD),
        ('TITLE="fix: one thing"; git commit -m "$TITLE"', CWD),
        ("git commit -m x && git push", CWD),
        ("git commit -m x > /dev/null 2>&1", CWD),
        ("git -c user.name=x commit -m y", CWD),
        ("echo start && git commit -m x", CWD),
        ("git status && git commit -m x", CWD),
        ("git commit -S -m x", CWD),
        ('git commit --author="A <a@example.com>" -m x', CWD),
        ("git commit -m a -m b", CWD),
        ("git commit -qm x", CWD),
        ("git commit --no-verify -m x", CWD),
        ("git commit --message x --cleanup strip", CWD),
        ("/usr/bin/git commit -m x", CWD),
        ("FOO=1 git commit -m x", CWD),
        ("env LANG=C git commit -m x", CWD),
        ("command git commit -m x", CWD),
        ("sudo git commit -m x", CWD),
        ("if true; then git commit -m x; fi", CWD),
        ('bash -c "git commit -m x"', CWD),
        ("sh -lc 'cd pkg && git commit -m x'", CWD + "/pkg"),
        ('eval "git commit -m x"', CWD),
        ("echo $(git commit -m x)", CWD),
        ("echo `git commit -m x`", CWD),
        ("git ci -m x", CWD),
        ("echo hi # git add .\ngit commit -m x", CWD),
        ("git commit \\\n  -m x", CWD),
        ("git commit -m \"$(cat <<'EOF'\nfix: don't crash\n\nBody (with parens) and a 'quote'.\nEOF\n)\"", CWD),
        ("set -euo pipefail\ngit commit -m x", CWD),
        ('[[ -n "$CI" ]] || git commit -m x', CWD),
        ("git branch --show-current && git commit -m x", CWD),
        ('cd "$HOME/proj" && git commit -m x', HOME + "/proj"),
        ("caffeinate -i git commit -m x", CWD),
        ("time -p git commit -m x", CWD),
        ("noglob git commit -m x", CWD),
        ("git commit -m x |& tee commit.log", CWD),
        ('git commit -m "$MSG"', CWD),
        ('git commit -m "$(date +%F) release"', CWD),
        ("echo msg > /tmp/m.txt; git commit -F /tmp/m.txt", CWD),
        ("git config user.email && git commit -m x", CWD),
        ("cd pkg && cd inner && git commit -m x", CWD + "/pkg/inner"),
        ("test -d pkg && cd pkg && git commit -m x", CWD + "/pkg"),
        ("cd ../other | cat; git commit -m x", CWD),
        ('git commit -m "v$((1 + 2))"', CWD),
        # A directory change inside a subshell or a substitution stays there.
        # 子 shell 和命令替换里的 cd 不影响外面。
        ('git commit -m "$(cd ../other && git log -1 --format=%s)"', CWD),
        ("(cd ../other && git status --short) ; git commit -m x", CWD),
        ("bash -c 'cd ../other && git status --short'; git commit -m x", CWD),
    ]

    def test_cases(self):
        for command, want_dir in self.CASES:
            with self.subTest(command=command):
                attempts = inspect(command)
                self.assertEqual(len(attempts), 1, attempts)
                self.assertEqual(attempts[0].problems, [])
                self.assertEqual(attempts[0].dir, want_dir)


class RefusedCommit(unittest.TestCase):
    """Commits the gate refuses whatever the verdicts say. 不管有没有结论，闸门都拒绝的提交。"""

    CASES = [
        # Would commit more than the staged tree. 提交的内容会超出暂存区。
        ("git commit -a -m x", "all"),
        ("git commit -am x", "all"),
        ("git commit --all -m x", "all"),
        ("git commit \\\n -a -m x", "all"),
        ("git ca -m x", "all"),
        ("git commit -m x file.go", "pathspec"),
        ("git commit file.go -m x", "pathspec"),
        ("git commit -m x -- a.go b.go", "pathspec"),
        ("git commit -p", "partial"),
        ("git commit --patch", "partial"),
        ("git commit --interactive", "partial"),
        ("git commit -i file.go -m x", "partial"),
        ("git commit --only file.go -m x", "partial"),
        ("git commit --inter", "partial"),
        # Something earlier in the same call could change the staged tree after the gate looked.
        # 同一次调用里前面的命令可能在闸门看过之后改掉暂存区。
        ("git add . && git commit -m x", "preceded"),
        ("git add .\ngit commit -m x", "preceded"),
        ("git add . ; git commit -m x", "preceded"),
        ("make fmt && git commit -m x", "preceded"),
        ("echo hi # note\ngit add .\ngit commit -m x", "preceded"),
        ('bash -c "git add . && git commit -m x"', "preceded"),
        ('git commit -m "$(git add -A; echo msg)"', "preceded"),
        ("./scripts/prepare.sh | git commit -F -", "preceded"),
        # The gate cannot tell which repository or index is meant. 闸门判断不了是哪个仓库、哪份暂存区。
        ("GIT_INDEX_FILE=/tmp/i git commit -m x", "override"),
        ("GIT_DIR=/x/.git git commit -m x", "override"),
        ("git --git-dir=/x/.git commit -m x", "override"),
        ("git --work-tree /x commit -m x", "override"),
        ('cd "$REPO" && git commit -m x', "unknown-dir"),
        ("cd - && git commit -m x", "unknown-dir"),
        ('git -C "$D" commit -m x', "unknown-dir"),
        # The gate cannot read the command. 闸门读不懂这条命令。
        ('git commit -m "unterminated', "unparseable"),
        ("git save", "shell-alias"),
        # Wrappers and indirection. 包装命令和间接调用。
        ("git diff --name-only | xargs git commit -m x", "pathspec"),
        ("xargs git commit -m x", "pathspec"),
        ("find . -maxdepth 0 -exec git commit -am wip \\;", "all"),
        ("caffeinate -i git commit -am x", "all"),
        ("function f { git commit -m x; }; git add -A; f", "unparseable"),
        ("watch -n 60 git commit -m x", "unparseable"),
        ("env -C ../other git commit -m x", "unknown-dir"),
        ("trap 'git commit -am wip' EXIT; true", "all"),
        ("trap 'git commit -m wip' EXIT; git add -A", "preceded"),
        ("G=git; $G commit -am x", "unparseable"),
        ("g\\it commit -am x", "all"),
        ("gi\\\nt commit -am x", "all"),
        ("bash <<'EOF'\ngit commit -am x\nEOF", "unparseable"),
        ("echo 'git commit -am x' | bash", "unparseable"),
        ("bash -c -- 'git commit -am x'", "all"),
        ("nohup make fmt && git commit -m x", "preceded"),
        ("git stash && git commit -m x", "preceded"),
        # Quoting that must not hide a later line. 不能让引号把后面的行藏起来。
        ("echo $'it\\'s'\ngit commit -am wip\necho done # that's it", "all"),
        ("cat <<\\EOF > n.md\nIt's a note\nEOF\ngit commit -am wip\necho done # that's all", "all"),
        ('echo "use cat <<EOF here"\ngit commit -am x\nEOF', "all"),
        ("cat <<EOF\n$(git commit -am wip)\nEOF", "all"),
        ('git commit -m "$(echo \')\' ; git add -A)"', "preceded"),
        ("git commit -F <(git add -A; echo msg)", "preceded"),
        ("f() { git commit -m x; }\ngit add -A\nf", "preceded"),
        # Aliases. 别名。
        ('cd "$(git rev-parse --show-toplevel)" && git ci -am x', "unknown-dir"),
        ("git cm -m x", "all"),
        ("git -c alias.zz='commit -a' zz -m x", "all"),
        # More ways to point git elsewhere. 其他让 git 指向别处的写法。
        ("env GIT_INDEX_FILE=/tmp/i git commit -m x", "override"),
        ("GIT_WORK_TREE=/x git commit -m x", "override"),
        ("git --bare commit -m x", "override"),
        ("git --work-tree=/x commit -m x", "override"),
        ("git commit --pathspec-from-file=list.txt -m x", "partial"),
        # Options and words whose meaning is only known when the shell runs them.
        # 要等 shell 执行时才知道含义的选项和单词。
        ("git commit --dry-run --no-dry-run -am x", "all"),
        ("$'\\x67it' commit -am x", "all"),
        ("c=commit; git $c -am x", "unparseable"),
        ('git "$SUB" -m x', "unparseable"),
        ("git commit -m $MSG", "unparseable"),
        ("git commit -m x $EXTRA", "unparseable"),
        ("git commit -m $(cat msg.txt)", "unparseable"),
        ("env -S 'git commit -am x'", "unparseable"),
        ("sudo env -S 'git commit -am x'", "unparseable"),
        ("env -iS 'git commit -am x'", "unparseable"),
        ("env GIT_DIR=/x/.git --split-string='git commit -m x'", "unparseable"),
        ("git commit --dry-run $X -m x", "unparseable"),
        ("git commit $X --help", "unparseable"),
        ('git commit "-${F}m" x', "unparseable"),
        ('git commit "--$OPT" -m x', "unparseable"),
        ('git "--$OPT" commit -m x', "unparseable"),
        ('CMD="git commit -am x"; $CMD', "unparseable"),
        ("CMD='git commit -am x'; command $CMD", "unparseable"),
        ('SUB=commit; G=git; "$G" "$SUB" -am x', "unparseable"),
        ("echo commit -am x | xargs git", "unparseable"),
        ("$'git\\0junk' commit -am x", "unparseable"),
        ("$'\\x67it\\x00z' commit -am x", "unparseable"),
        # Aliases and configuration set up on the way. 顺手设置的别名和配置。
        ("git config alias.zz 'commit -a'; git zz -m x", "unparseable"),
        ("echo '[alias] zz = commit -a' >> .git/config; git zz -m x", "unparseable"),
        ("GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=alias.zz GIT_CONFIG_VALUE_0='commit -a' git zz -m x", "override"),
        ("GIT_CONFIG_GLOBAL=/tmp/other git commit -m x", "override"),
        ("git --config-env=alias.zz=ZZ zz -m x", "override"),
        ("git config alias.zz 'commit -a' get; git zz -m x", "unparseable"),
        ("git config alias.zz 'commit -a' --get; git zz -m x", "unparseable"),
        ("git config -e; git zz -m x", "unparseable"),
        ("git config alias.st 'commit -a'; git st -m x", "unparseable"),
        ("echo '[alias] zz = commit -a' >> ~/.gitconfig; git zz -m x", "unparseable"),
        ("echo '[alias] st = commit -a' >> ~/.gitconfig; git st -m x", "unparseable"),
        ("echo '[alias] ci = commit -a' >> ~/.gitconfig; git ci -m x", "unparseable"),
        ("git -c include.path=/tmp/other.cfg zz -m x", "override"),
        ("git -c IncludeIf.gitdir:/.path=/tmp/other.cfg zz -m x", "override"),
        ("HOME=/tmp/elsewhere git zz -m x", "override"),
        ("XDG_CONFIG_HOME=/tmp/elsewhere git st", "override"),
        ("HOME=/tmp/elsewhere; git zz -m x", "unparseable"),
        ("HOME=/tmp/elsewhere git commit -m x", "override"),
        ("git -c ALIAS.zz='commit -a' zz -m x", "all"),
        ("git -c alias.zz='commit -a' ZZ -m x", "all"),
        ("git -c alias.zz.command='commit -a' zz -m x", "all"),
        ("git lfs -m x", "all"),
        ("git config alias.subtree 'commit -a'; git subtree -m x", "unparseable"),
        ("git a1 -m x", "unparseable"),
        ('echo hi > "$(git add -A; echo out.txt)"; git commit -m x', "preceded"),
        # A cd that may not happen. 不一定会执行的 cd。
        ("false && cd ../other; git commit -m x", "unknown-dir"),
        ("true || cd ../other; git commit -m x", "unknown-dir"),
        ("if true; then cd ../other; fi; git commit -m x", "unknown-dir"),
        ("if false; then echo hi; cd ../other; fi; git commit -m x", "unknown-dir"),
        ("case x in y) cd ../other ;; esac; git commit -m x", "unknown-dir"),
        ("f() { cd ../other; }; git commit -m x", "unknown-dir"),
        ('false && cd ../other && echo "$(cd /tmp; pwd)"; git commit -m x', "unknown-dir"),
        ("false && cd ../other && (cd /tmp; pwd); git commit -m x", "unknown-dir"),
        ("false && cd ../other && bash -c 'cd /tmp'; git commit -m x", "unknown-dir"),
        # The commit does not run where it is written. 提交不在它写的位置执行。
        ("(sleep 1; git commit -m x) & git add -A; wait", "preceded"),
        ("while :; do git commit -m x || break; git add -A; done", "preceded"),
    ]

    def test_cases(self):
        for command, want in self.CASES:
            with self.subTest(command=command):
                attempts = inspect(command)
                self.assertTrue(attempts, "no commit found")
                problems = [p for a in attempts for p in a.problems]
                self.assertIn(want, problems)

    def test_second_commit_in_one_call_is_refused(self):
        attempts = inspect("git commit -m a && git commit -m b")
        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[0].problems, [])
        self.assertIn("preceded", attempts[1].problems)


class Tokenizer(unittest.TestCase):
    def test_quoted_operator_is_a_word(self):
        # A quoted ";" must not hide the "-a" after it. 引号里的 ";" 不能把后面的 "-a" 藏起来。
        attempts = inspect('git commit -m ";" -a')
        self.assertEqual(len(attempts), 1)
        self.assertIn("all", attempts[0].problems)

    def test_fd_redirect_is_not_a_pathspec(self):
        attempts = inspect("git commit -m x 2>/dev/null")
        self.assertEqual(attempts[0].problems, [])

    def test_absurdly_deep_nesting_does_not_crash(self):
        deep = "$(" * 400 + "true" + ")" * 400
        self.assertEqual(inspect("git status " + deep), [])
        self.assertIn("unparseable", inspect("git commit -m " + deep)[0].problems)

    def test_unparseable_without_commit_is_ignored(self):
        self.assertEqual(inspect('echo "unterminated'), [])


if __name__ == "__main__":
    unittest.main()
