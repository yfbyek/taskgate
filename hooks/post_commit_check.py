#!/usr/bin/env python3
"""taskgate post-commit check: a PostToolUse hook on the Bash tool.

The commit gate looks at the staged tree before `git commit` runs. A git hook such as pre-commit can
still change what is staged between that look and the commit (formatters that re-stage files do this).
This check runs after the Bash call: if a commit was made and its tree is not the tree the gate allowed,
it says so. It cannot undo the commit; it exits 2 so that Claude is told, and stays quiet otherwise.
Any error in this script is reported and ignored: it must never get in the way of a finished call.

taskgate 提交后的核对：挂在 Bash 工具上的 PostToolUse hook。

提交闸门在 `git commit` 执行之前看暂存树。pre-commit 这类 git 钩子仍然可能在这之后、提交之前改动暂存区
（会重新暂存文件的格式化工具就是这样）。本脚本在 Bash 调用结束后运行：如果确实产生了提交，而它的树不是闸门
放行的那棵，就说出来。它撤销不了提交；它以退出码 2 结束，让 Claude 知道，其余情况不出声。
本脚本自己出的任何错都只报告、不影响：它不能妨碍一次已经执行完的调用。
"""
import json
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

QUIET = 0
WARN = 2


def main():
    import gatelib

    data = json.loads(sys.stdin.read())
    if not isinstance(data, dict) or data.get("tool_name") != "Bash":
        return QUIET
    tool_input = data.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    cwd = data.get("cwd")
    if not isinstance(command, str) or not isinstance(cwd, str) or not cwd:
        return QUIET

    code = QUIET
    seen = set()
    for attempt in gatelib.inspect_command(command, cwd):
        if not attempt.dir or attempt.dir in seen:
            continue
        seen.add(attempt.dir)
        try:
            state = gatelib.state_dir(attempt.dir)
            head = gatelib.head_commit(attempt.dir)
            # Keep the note while HEAD has not moved: the commit has not happened (yet).
            # HEAD 没动就留着记录：提交还没有发生。
            note = gatelib.take_allowed(state, keep=lambda n: n.get("head") == head)
            if note is None or note.get("head") == head:
                continue
            committed = gatelib.run_git(attempt.dir, "rev-parse", "HEAD^{tree}").strip()
        except gatelib.GateError:
            continue
        if committed == note.get("tree"):
            gatelib.log_event(state, {"event": "post-commit", "result": "match", "tree": committed})
            continue
        gatelib.log_event(state, {"event": "post-commit", "result": "mismatch", "reviewed": note.get("tree"),
                                  "committed": committed})
        sys.stderr.write(
            "taskgate: the commit just made in %s does not hold the tree that was reviewed and verified.\n"
            "  reviewed:  %s\n  committed: %s\n"
            "A git hook (pre-commit, for example) probably changed what was staged after the gate looked.\n"
            "Tell the user now. Do not amend, reset or push on your own.\n"
            "taskgate：刚才在这个仓库里产生的提交，内容不是审查和核对过的那棵树。多半是 git 钩子（例如 pre-commit）"
            "在闸门检查之后改了暂存区。现在就告诉用户；不要自己 amend、reset 或 push。\n"
            % (attempt.dir, note.get("tree"), committed))
        code = WARN
    return code


if __name__ == "__main__":
    try:
        result = main()
    except BaseException as exc:  # never get in the way of a call that has already run
        sys.stderr.write("taskgate: post-commit check failed and was skipped: %s: %s\n" % (type(exc).__name__, exc))
        result = QUIET
    sys.exit(result)
