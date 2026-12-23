#!/usr/bin/env python3
"""taskgate verdict recorder: runs when a subagent finishes or hands its report back.

It looks at the last line of the report that mentions TASKGATE-VERDICT, and records a verdict only when
all of these hold:
  - Claude Code reports the agent type as taskgate:review or taskgate:verify;
  - that line is the last line of the report, is in the exact form, and names the same kind;
  - the tree hash on it equals `git write-tree` right now;
  - for a PASS, the working tree matches the staged tree (no unstaged edits, no untracked files, no
    files hidden from git status), because the checks ran on the files on disk.
When the line is there but is not a valid verdict (malformed, quoted, followed by more text), the agent's
latest word on this tree is not a PASS, so any PASS it recorded earlier for the staged tree is removed.
A report with no such line changes nothing. Refusals are noted, with the reason, for the commit gate to
show. This script always exits 0: it must never stop a subagent from finishing. A verdict that is not
recorded simply leaves the gate closed.

taskgate 结论记录：subagent 结束或交回报告时运行。

它看报告里最后一处提到 TASKGATE-VERDICT 的那一行，下面几条都成立才记录：
  - Claude Code 报的 agent 类型是 taskgate:review 或 taskgate:verify；
  - 这一行是报告的最后一行，格式完全符合，写的是同一种结论；
  - 行里的树哈希等于此刻的 `git write-tree`；
  - 结论是 PASS 时，工作区和暂存树一致（没有未暂存的改动、没有未跟踪的文件、没有 git status 看不到的改动），
    因为检查是对着磁盘上的文件跑的。
这一行存在但不是合格的结论时（格式不对、是引用、后面还有别的字），说明这个 agent 对这棵树最新的说法不是 PASS，
它之前为当前暂存树记下的 PASS 会被删掉。报告里没有这样的行则什么都不改。拒收的结论连同原因记下来，提交闸门会显示。
本脚本总是退出 0：它不能挡住 subagent 结束。没记上的结论只会让闸门继续关着。
"""
import json
import os
import re
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

AGENT_KIND = {"taskgate:review": "review", "taskgate:verify": "verify"}
# One whole line. Backticks or asterisks around it are tolerated; a leading ">" (a quotation) is not.
# 完整的一行。两边的反引号或星号可以有；开头的 ">"（引用）不行。
VERDICT_LINE = re.compile(
    r"^[ \t*`]*TASKGATE-VERDICT:[ \t]*(review|verify)[ \t]+(PASS|FAIL)[ \t]+tree=([0-9a-f]{40,64})"
    r"(?:[ \t]+dir=(.*?))?[ \t*`]*$",
    re.M,
)
MARK = "TASKGATE-VERDICT"


def handback_marker(data):
    """A file that says "this agent's report already came through SubagentHandback".
    一个文件，表示「这个 agent 的报告已经通过 SubagentHandback 交过了」。"""
    name = "taskgate-handback-%s-%s" % (data.get("session_id"), data.get("agent_id"))
    base = os.environ.get("CLAUDE_PLUGIN_DATA") or tempfile.gettempdir()
    return os.path.join(base, re.sub(r"[^A-Za-z0-9_.-]", "_", name))


def report_text(data):
    """The subagent's report, wherever this event carries it. 这个事件里 subagent 报告所在的字段。"""
    if data.get("hook_event_name") == "SubagentStop":
        return data.get("last_assistant_message")
    if data.get("tool_name") == "SubagentHandback":
        tool_input = data.get("tool_input")
        return tool_input.get("message") if isinstance(tool_input, dict) else None
    return None


def refuse(gatelib, directories, kind, reason, event, cancel_pass):
    """Note a refused verdict in the first of `directories` that is a repository. With `cancel_pass`, also
    remove the PASS of this kind recorded for the tree staged there now.
    在 `directories` 里第一个是仓库的目录记下拒收。`cancel_pass` 为真时，同时删掉那里当前暂存树的这类 PASS。"""
    sys.stderr.write("taskgate: %s verdict not recorded: %s\n" % (kind, reason))
    for directory in directories:
        if not isinstance(directory, str) or not directory:
            continue
        try:
            state = gatelib.state_dir(directory)
            staged = gatelib.staged_tree(directory)
        except gatelib.GateError:
            continue
        if cancel_pass:
            gatelib.remove_verdict(state, staged, kind)
        gatelib.write_rejection(state, kind, {"kind": kind, "tree": staged, "reason": reason, "time": gatelib.now()})
        gatelib.log_event(state, dict(event, recorded=False, reason=reason, cancelled_pass=bool(cancel_pass)))
        return


def main():
    import gatelib

    data = json.loads(sys.stdin.read())
    if not isinstance(data, dict):
        return
    kind = AGENT_KIND.get(data.get("agent_type"))
    if kind is None:
        return
    # A subagent that hands its report back through SubagentHandback then stops with a closing remark.
    # The report has been dealt with; the remark is not a report.
    # 通过 SubagentHandback 交回报告的 subagent，随后带着一句收尾的话结束。报告已经处理过，那句话不是报告。
    marker = handback_marker(data)
    if data.get("hook_event_name") == "SubagentStop":
        if os.path.exists(marker):
            os.unlink(marker)
            return
    elif data.get("tool_name") == "SubagentHandback":
        try:
            os.makedirs(os.path.dirname(marker), exist_ok=True)
            open(marker, "w").close()
        except OSError:
            pass
    text = report_text(data)
    if not isinstance(text, str) or MARK not in text:
        return
    cwd = data.get("cwd")
    event = {"event": "verdict", "kind": kind, "agent_id": data.get("agent_id"), "via": data.get("hook_event_name")}

    # Lines of the report, leaving out blank lines and bare code fences.
    # 报告的各行，不算空行和只有代码围栏的行。
    lines = [line.rstrip("\r") for line in text.splitlines() if line.strip(" \t\r`")]
    last = [line for line in lines if MARK in line][-1]
    match = VERDICT_LINE.match(last)
    if match is None:
        refuse(gatelib, [cwd], kind, "its verdict line is not in the required form: %r" % last.strip()[:120],
               event, cancel_pass=True)
        return
    claimed_kind, verdict, tree, directory = match.groups()
    directory = (directory or "").strip() or cwd
    event.update(verdict=verdict, tree=tree)
    if lines[-1] != last:
        refuse(gatelib, [directory, cwd], kind, "the verdict line is not the last line of the report", event,
               cancel_pass=True)
        return
    if claimed_kind != kind:
        refuse(gatelib, [directory, cwd], kind, "a %s agent reported a %s verdict" % (kind, claimed_kind), event,
               cancel_pass=False)
        return

    try:
        state = gatelib.state_dir(directory)
        current = gatelib.staged_tree(directory)
        dirty = gatelib.dirty_paths(directory) if verdict == "PASS" and current == tree else []
    except gatelib.GateError as exc:
        refuse(gatelib, [cwd], kind, "could not inspect %s: %s" % (directory, exc), event, cancel_pass=True)
        return
    if current != tree:
        refuse(gatelib, [directory], kind,
               "the verdict names tree %s but the staged tree is %s" % (tree[:12], current[:12]), event,
               cancel_pass=False)
        return
    if dirty:
        shown = "; ".join(dirty[:5]) + ("; ..." if len(dirty) > 5 else "")
        refuse(gatelib, [directory], kind, "the working tree differs from the staged tree (%s)" % shown, event,
               cancel_pass=False)
        return

    gatelib.write_verdict(state, {"kind": kind, "verdict": verdict, "tree": tree, "agent_type": data.get("agent_type"),
                                  "agent_id": data.get("agent_id"), "session_id": data.get("session_id"),
                                  "via": data.get("hook_event_name"), "recorded_at": gatelib.now()})
    try:
        os.unlink(gatelib.rejection_path(state, kind))
    except OSError:
        pass
    gatelib.log_event(state, dict(event, recorded=True))


if __name__ == "__main__":
    try:
        main()
    except BaseException as exc:  # never block the subagent; no record means the gate stays closed
        sys.stderr.write("taskgate: verdict recorder failed, nothing recorded: %s: %s\n" % (type(exc).__name__, exc))
    sys.exit(0)
