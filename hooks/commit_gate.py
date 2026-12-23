#!/usr/bin/env python3
"""taskgate commit gate: a PreToolUse hook on the Bash tool.

Exit 0 lets the Bash call run. Exit 2 blocks it and gives the text on stderr to Claude.

The decision, in order:
  1. The command contains no `git commit`: allow.
  2. A `git commit` that would record something other than the staged tree, or whose staged tree
     could change before it runs, or whose repository cannot be worked out: block.
  3. The repository has switched the gate off in .taskgate/config.json: allow.
  4. The staged tree (git write-tree) has a recorded review PASS and a recorded verify PASS: allow.
  5. Anything else, including any error in this script: block.

taskgate 提交闸门：挂在 Bash 工具上的 PreToolUse hook。

退出码 0 放行这次 Bash 调用；退出码 2 拦下，stderr 的文字交给 Claude。

判断顺序：
  1. 命令里没有 `git commit`：放行。
  2. `git commit` 提交的不是暂存树，或者暂存树在它执行前可能被改，或者判断不出是哪个仓库：拦。
  3. 这个仓库在 .taskgate/config.json 里关掉了闸门：放行。
  4. 暂存树（git write-tree）有 review 通过和 verify 通过两条记录：放行。
  5. 其余情况，包括本脚本出的任何错：拦。
"""
import json
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

ALLOW = 0
BLOCK = 2

HOW_TO_PASS = (
    "What to do: stage the change, then dispatch the taskgate:review and taskgate:verify subagents on it. "
    "Each records its verdict for the staged tree when it hands back; staging anything afterwards needs new "
    "verdicts. Do not write verdict records yourself and do not look for another way to commit. If this block "
    "looks wrong, stop and tell the user.\n"
    "怎么办：先暂存改动，再派 taskgate:review 和 taskgate:verify 去看。它们交回时各自记下针对暂存树的结论；"
    "之后再暂存任何东西都要重新过。不要自己写结论记录，也不要换别的办法提交。觉得拦错了就停下告诉用户。"
)


def block(lines):
    sys.stderr.write("taskgate: commit blocked / 提交被拦下\n")
    for line in lines:
        sys.stderr.write("  " + line + "\n")
    sys.stderr.write(HOW_TO_PASS + "\n")
    return BLOCK


def check_repository(gatelib, directory, command):
    """Decide for one clean `git commit` in `directory`. Returns (allowed, lines to show when blocked).
    对 `directory` 里一次干净的 `git commit` 做决定。返回（是否放行，拦下时要显示的几行）。"""
    state = gatelib.state_dir(directory)
    if not gatelib.gate_enabled(directory):
        gatelib.log_event(state, {"event": "gate", "decision": "allow", "why": "gate disabled in config",
                                  "command": command[:200]})
        return True, []
    tree = gatelib.staged_tree(directory)
    lines = ["repository: " + directory, "staged tree: " + tree]
    missing = []
    for kind in gatelib.KINDS:
        verdict = gatelib.read_verdict(state, tree, kind)
        if verdict == "PASS":
            lines.append("- %s: PASS" % kind)
            continue
        missing.append(kind)
        if verdict == "FAIL":
            lines.append("- %s: FAIL recorded for this tree" % kind)
        else:
            lines.append("- %s: no verdict recorded for this tree" % kind)
            rejected = gatelib.read_rejection(state, kind)
            if rejected:
                lines.append("  the last %s verdict was not recorded: %s" % (kind, rejected.get("reason", "?")))
    if not missing:
        gatelib.write_allowed(state, tree, gatelib.head_commit(directory))
    gatelib.log_event(state, {"event": "gate", "decision": "block" if missing else "allow", "tree": tree,
                              "missing": missing, "command": command[:200]})
    return not missing, lines


def main():
    import gatelib

    data = json.loads(sys.stdin.read())
    if not isinstance(data, dict):
        raise gatelib.GateError("hook input is not a JSON object")
    tool = data.get("tool_name")
    if not isinstance(tool, str) or not tool:
        raise gatelib.GateError("hook input has no tool_name")
    if tool != "Bash":
        return ALLOW
    tool_input = data.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        raise gatelib.GateError("hook input has no Bash command")
    cwd = data.get("cwd")
    if not isinstance(cwd, str) or not cwd:
        cwd = os.getcwd()

    attempts = gatelib.inspect_command(command, cwd)
    if not attempts:
        return ALLOW

    refused = []
    for attempt in attempts:
        for problem in attempt.problems:
            text = "- " + gatelib.PROBLEM_TEXT[problem]
            if text not in refused:
                refused.append(text)
    if refused:
        for attempt in attempts:
            if attempt.dir:
                try:
                    gatelib.log_event(gatelib.state_dir(attempt.dir),
                                      {"event": "gate", "decision": "block", "command": command[:200],
                                       "problems": sorted({p for a in attempts for p in a.problems})})
                except gatelib.GateError:
                    pass
                break
        return block(refused)

    for attempt in attempts:
        allowed, lines = check_repository(gatelib, attempt.dir, command)
        if not allowed:
            return block(lines)
    return ALLOW


if __name__ == "__main__":
    try:
        code = main()
    except BaseException as exc:  # fail closed: any error blocks / 出错默认阻止：任何错误都拦
        sys.stderr.write("taskgate: the commit gate could not finish its check, so it is blocking this call.\n")
        sys.stderr.write("taskgate：提交闸门没能完成检查，所以拦下这次调用。\n")
        sys.stderr.write("  %s: %s\n" % (type(exc).__name__, exc))
        code = BLOCK
    sys.exit(code)
