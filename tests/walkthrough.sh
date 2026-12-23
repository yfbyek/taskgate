#!/usr/bin/env bash
# Commit-gate walkthrough: runs the two hook scripts against throwaway git repositories and shows,
# scenario by scenario, that the gate blocks what it should block and allows what it should allow.
# Nothing here calls Claude; each step feeds a hook the same JSON that Claude Code would send it.
#
# 提交闸门演练：拿一次性的 git 仓库跑两个 hook 脚本，逐个场景证明该拦的拦、该放的放。
# 这里不调用 Claude；每一步喂给 hook 的 JSON 和 Claude Code 发给它的一样。
#
# Usage / 用法: tests/walkthrough.sh        (PYTHON=python3.9 tests/walkthrough.sh to pick an interpreter)
set -u

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
GATE="$ROOT/hooks/commit_gate.py"
REC="$ROOT/hooks/record_verdict.py"
POST="$ROOT/hooks/post_commit_check.py"
PY="${PYTHON:-python3}"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/taskgate-walk.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
pass=0
fail=0

# Keep the caller's git configuration and identity out of the walkthrough.
# 不让调用者的 git 配置和身份影响演练。
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
export GIT_AUTHOR_NAME=walk GIT_AUTHOR_EMAIL=walk@example.invalid
export GIT_COMMITTER_NAME=walk GIT_COMMITTER_EMAIL=walk@example.invalid
# The recorder keeps small marker files in the plugin data directory; point it inside the work directory.
# 记录脚本会在插件数据目录里放小的标记文件；让它指到工作目录里面。
export CLAUDE_PLUGIN_DATA="$WORK/plugin-data"

# gate <cwd> <command>: run the commit gate as a PreToolUse hook on a Bash call; returns its exit code.
# gate <cwd> <命令>：把提交闸门当作 Bash 调用的 PreToolUse hook 跑一次，返回它的退出码。
gate() {
  "$PY" -c 'import json, sys
print(json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash", "session_id": "walk",
                  "cwd": sys.argv[1], "tool_input": {"command": sys.argv[2]}}))' "$1" "$2" |
    "$PY" "$GATE" 2>"$WORK/stderr"
}

# verdict <stop|handback> <agent type> <cwd> <report text>: run the recorder the way Claude Code does
# when a subagent finishes (SubagentStop) or hands its report back (PreToolUse on SubagentHandback).
# verdict <stop|handback> <agent 类型> <cwd> <报告正文>：照 subagent 结束（SubagentStop）或交回报告
# （SubagentHandback 的 PreToolUse）时 Claude Code 的做法跑一次记录脚本。
# Each call is a new agent unless AGENT_ID is set. 每次调用算一个新的 agent，除非设了 AGENT_ID。
agent_seq=0
verdict() {
  agent_seq=$((agent_seq + 1))
  "$PY" -c 'import json, sys
event, agent_type, cwd, text, agent_id = sys.argv[1:6]
base = {"session_id": "walk", "agent_id": agent_id, "agent_type": agent_type, "cwd": cwd}
if event == "stop":
    base.update(hook_event_name="SubagentStop", last_assistant_message=text)
else:
    base.update(hook_event_name="PreToolUse", tool_name="SubagentHandback", tool_input={"message": text})
print(json.dumps(base))' "$1" "$2" "$3" "$4" "${AGENT_ID:-agent-$agent_seq}" | "$PY" "$REC" 2>>"$WORK/recorder-stderr"
  local code=$?
  if [ "$code" -ne 0 ]; then
    fail=$((fail + 1))
    printf '  WRONG the recorder exited %s; it must always exit 0\n' "$code"
  fi
}

# report <review|verify> <PASS|FAIL> <repo>: a subagent report ending in a verdict line for the staged tree.
# report <review|verify> <PASS|FAIL> <仓库>：一份 subagent 报告，结尾是针对当前暂存树的结论行。
report() {
  printf 'Findings: none.\n\nTASKGATE-VERDICT: %s %s tree=%s dir=%s\n' "$1" "$2" "$(git -C "$3" write-tree)" "$3"
}

# expect <BLOCK|ALLOW> <description> <exit code>
expect() {
  local want="$1" desc="$2" code="$3" got
  case "$code" in
    0) got=ALLOW ;;
    2) got=BLOCK ;;
    *) got="ERROR($code)" ;;
  esac
  if [ "$got" = "$want" ]; then
    pass=$((pass + 1))
    printf '  ok    %-5s  %s\n' "$got" "$desc"
  else
    fail=$((fail + 1))
    printf '  WRONG %-5s  %s   (wanted %s)\n' "$got" "$desc" "$want"
    sed 's/^/          | /' "$WORK/stderr"
  fi
}

# post <cwd> <command>: run the post-commit check as a PostToolUse hook on a Bash call that has finished.
# post <cwd> <命令>：把提交后的核对当作一次已执行完的 Bash 调用的 PostToolUse hook 跑一次。
post() {
  "$PY" -c 'import json, sys
print(json.dumps({"hook_event_name": "PostToolUse", "tool_name": "Bash", "session_id": "walk",
                  "cwd": sys.argv[1], "tool_input": {"command": sys.argv[2]}}))' "$1" "$2" |
    "$PY" "$POST" 2>"$WORK/stderr"
}

# expect_post <QUIET|WARN> <description> <exit code>: exit 2 hands a warning to Claude, exit 0 says nothing.
# expect_post <QUIET|WARN> <说明> <退出码>：退出码 2 是把警告交给 Claude，0 是什么都不说。
expect_post() {
  local want="$1" desc="$2" code="$3" got
  case "$code" in
    0) got=QUIET ;;
    2) got=WARN ;;
    *) got="ERROR($code)" ;;
  esac
  if [ "$got" = "$want" ]; then
    pass=$((pass + 1))
    printf '  ok    %-5s  %s\n' "$got" "$desc"
  else
    fail=$((fail + 1))
    printf '  WRONG %-5s  %s   (wanted %s)\n' "$got" "$desc" "$want"
    sed 's/^/          | /' "$WORK/stderr"
  fi
}

# both_pass <repo>: record a review PASS and a verify PASS for what is staged in <repo>.
# both_pass <仓库>：给 <仓库> 里暂存的内容记上 review 和 verify 两个通过。
both_pass() {
  verdict stop taskgate:review "$1" "$(report review PASS "$1")"
  verdict stop taskgate:verify "$1" "$(report verify PASS "$1")"
}

# new_repo <name>: a repository with one commit and one staged change. Prints its path.
# new_repo <名字>：建一个有一次提交、暂存了一处改动的仓库，打印路径。
new_repo() {
  local dir="$WORK/$1"
  mkdir -p "$dir"
  git -C "$dir" init -q -b main
  echo "one" >"$dir/a.txt"
  git -C "$dir" add a.txt
  git -C "$dir" commit -q -m "initial"
  echo "two" >>"$dir/a.txt"
  git -C "$dir" add a.txt
  # Resolve symlinks (macOS /var -> /private/var) so paths compare equal. 解析软链，路径才比得上。
  (cd "$dir" && pwd -P)
}

echo "1. Commands that are not a commit pass straight through / 不是提交的命令直接放行"
R="$(new_repo basics)"
gate "$R" "ls -la";                         expect ALLOW "ls -la" $?
gate "$R" "git status";                     expect ALLOW "git status" $?
gate "$R" "git log --grep=commit";          expect ALLOW "git log --grep=commit" $?
gate "$R" 'echo "git commit -m x"';         expect ALLOW 'echo "git commit -m x"' $?
gate "$R" "git commit --dry-run";           expect ALLOW "git commit --dry-run" $?

echo "2. A commit needs a review PASS and a verify PASS for the staged tree / 提交要有针对暂存树的 review 和 verify 两个通过"
gate "$R" 'git commit -m "change"';         expect BLOCK "no verdicts yet" $?
verdict stop taskgate:review "$R" "$(report review PASS "$R")"
gate "$R" 'git commit -m "change"';         expect BLOCK "review PASS only" $?
verdict stop taskgate:verify "$R" "$(report verify PASS "$R")"
gate "$R" 'git commit -m "change"';         expect ALLOW "review PASS + verify PASS" $?
gate "$WORK" "cd $R && git commit -m x";    expect ALLOW "same commit via cd <repo> && git commit" $?
gate "$WORK" "git -C $R commit -m x";       expect ALLOW "same commit via git -C <repo>" $?
gate "$R" "git commit -m \"\$(cat <<'EOF'
fix: don't crash

Body (with parens).
EOF
)\"";                                       expect ALLOW "heredoc commit message" $?
gate "$R" "git commit -m x && git push";    expect ALLOW "commit followed by another command" $?

echo "3. Verdicts stop counting when the staged content changes / 暂存内容一变，旧结论就不算数"
echo "three" >>"$R/a.txt"
git -C "$R" add a.txt
gate "$R" 'git commit -m "change"';         expect BLOCK "staged tree changed after the verdicts" $?
verdict stop taskgate:review "$R" "$(report review PASS "$R")"
verdict stop taskgate:verify "$R" "$(report verify FAIL "$R")"
gate "$R" 'git commit -m "change"';         expect BLOCK "review PASS + verify FAIL" $?
verdict stop taskgate:verify "$R" "$(report verify PASS "$R")"
gate "$R" 'git commit -m "change"';         expect ALLOW "verify re-run and passed" $?
verdict stop taskgate:review "$R" "$(report review FAIL "$R")"
gate "$R" 'git commit -m "change"';         expect BLOCK "a later review FAIL replaces the PASS" $?
verdict stop taskgate:review "$R" "$(report review PASS "$R")"

echo "4. Commits that would include more than the reviewed tree / 会带上审过的树以外内容的提交"
gate "$R" "git commit -am x";               expect BLOCK "git commit -a" $?
gate "$R" "git commit -m x a.txt";          expect BLOCK "git commit <path>" $?
gate "$R" "git add . && git commit -m x";   expect BLOCK "git add in the same call" $?
gate "$R" "make fmt && git commit -m x";    expect BLOCK "another command before the commit" $?
gate "$R" 'bash -c "git add -A && git commit -m x"'
expect BLOCK "the same thing inside bash -c" $?

echo "5. Verdicts the recorder refuses / 记录脚本不收的结论"
R2="$(new_repo recorder)"
T="$(git -C "$R2" write-tree)"
verdict stop taskgate:review "$R2" "As the earlier report said:
> TASKGATE-VERDICT: review PASS tree=$T dir=$R2"
verdict stop taskgate:verify "$R2" "As the earlier report said:
> TASKGATE-VERDICT: verify PASS tree=$T dir=$R2"
gate "$R2" "git commit -m x";               expect BLOCK "verdict lines that are quotations" $?
verdict stop taskgate:implement "$R2" "$(report review PASS "$R2")"
verdict stop taskgate:implement "$R2" "$(report verify PASS "$R2")"
gate "$R2" "git commit -m x";               expect BLOCK "verdict lines printed by the implement agent" $?
verdict stop taskgate:review "$R2" "$(report verify PASS "$R2")"
verdict stop taskgate:verify "$R2" "$(report review PASS "$R2")"
gate "$R2" "git commit -m x";               expect BLOCK "review agent claiming verify, and the reverse" $?
verdict stop taskgate:review "$R2" "TASKGATE-VERDICT: review PASS tree=0000000000000000000000000000000000000000 dir=$R2"
verdict stop taskgate:verify "$R2" "TASKGATE-VERDICT: verify PASS tree=0000000000000000000000000000000000000000 dir=$R2"
gate "$R2" "git commit -m x";               expect BLOCK "verdict for a tree that is not the staged one" $?
# The agents looked at tree T, but more was staged before they handed back. Their verdicts are refused,
# and stay refused when T is staged again.
# agent 看的是树 T，交回之前又暂存了别的东西。它们的结论不收；之后再把 T 暂存回来也不算。
OLD_REVIEW="$(report review PASS "$R2")"
OLD_VERIFY="$(report verify PASS "$R2")"
echo "later" >>"$R2/a.txt"
git -C "$R2" add a.txt
verdict stop taskgate:review "$R2" "$OLD_REVIEW"
verdict stop taskgate:verify "$R2" "$OLD_VERIFY"
git -C "$R2" read-tree "$T"
git -C "$R2" checkout-index -f a.txt
gate "$R2" "git commit -m x";               expect BLOCK "verdicts handed back after the staged tree had moved on" $?
echo "unstaged" >>"$R2/a.txt"
verdict stop taskgate:review "$R2" "$(report review PASS "$R2")"
verdict stop taskgate:verify "$R2" "$(report verify PASS "$R2")"
gate "$R2" "git commit -m x";               expect BLOCK "PASS while the working tree had unstaged edits" $?
git -C "$R2" checkout -q -- a.txt
echo "new" >"$R2/untracked.txt"
verdict stop taskgate:review "$R2" "$(report review PASS "$R2")"
verdict stop taskgate:verify "$R2" "$(report verify PASS "$R2")"
gate "$R2" "git commit -m x";               expect BLOCK "PASS while an untracked file was present" $?
rm "$R2/untracked.txt"
mkdir -p "$R2/.taskgate/tasks"
echo "ledger" >"$R2/.taskgate/tasks/demo.md"
verdict handback taskgate:review "$R2" "$(report review PASS "$R2")"
verdict handback taskgate:verify "$R2" "$(report verify PASS "$R2")"
gate "$R2" "git commit -m x";               expect ALLOW "clean tree, verdicts delivered through SubagentHandback" $?
[ "$(git -C "$R2" write-tree)" = "$T" ] || { fail=$((fail + 1)); echo "  WRONG the staged tree moved during section 5"; }

echo "5b. A newer report from the same agent that does not end in a valid PASS cancels its PASS / 同一个 agent 后来的报告不是以合格的 PASS 结尾，原来的 PASS 作废"
verdict stop taskgate:review "$R2" "Earlier round:
> TASKGATE-VERDICT: review PASS tree=$T dir=$R2

Now there is one blocker.
TASKGATE-VERDICT: review FAIL tree=$T (1 blocker)"
gate "$R2" "git commit -m x";               expect BLOCK "report quotes an old PASS and ends in a malformed FAIL" $?
verdict stop taskgate:review "$R2" "$(report review PASS "$R2")"
gate "$R2" "git commit -m x";               expect ALLOW "reviewed again, PASS" $?
verdict stop taskgate:review "$R2" "**TASKGATE-VERDICT: review FAIL tree=$T dir=$R2** - see findings"
gate "$R2" "git commit -m x";               expect BLOCK "FAIL line with words after it" $?
verdict stop taskgate:review "$R2" "$(report review PASS "$R2")"
verdict stop taskgate:review "$R2" "TASKGATE-VERDICT: review FAIL tree=$T dir=$R2."
gate "$R2" "git commit -m x";               expect BLOCK "FAIL line whose dir= is not a directory" $?
verdict stop taskgate:review "$R2" "$(report review PASS "$R2")"
verdict stop taskgate:review "$R2" "$(report review PASS "$R2")
P.S. one more thought about this change."
gate "$R2" "git commit -m x";               expect BLOCK "PASS line that is not the last line" $?
verdict stop taskgate:review "$R2" "$(printf '```\n%s\n```' "$(report review PASS "$R2")")"
gate "$R2" "git commit -m x";               expect ALLOW "PASS line followed only by a closing code fence" $?
verdict stop taskgate:review "$R2" "Report delivered."
gate "$R2" "git commit -m x";               expect ALLOW "closing message with no verdict line changes nothing" $?
# In auto mode the report goes through SubagentHandback, and the agent then stops with a closing remark.
# That remark is not the report, whatever it says.
# 自动模式下报告走 SubagentHandback，之后 agent 带着一句收尾的话结束。那句话不是报告，不管它说了什么。
AGENT_ID=auto-1 verdict handback taskgate:review "$R2" "$(report review PASS "$R2")"
AGENT_ID=auto-1 verdict stop taskgate:review "$R2" "Delivered my report; it ends with TASKGATE-VERDICT: review PASS."
gate "$R2" "git commit -m x";               expect ALLOW "closing remark after a hand-back is ignored" $?
AGENT_ID=auto-1 verdict stop taskgate:review "$R2" "A later run by an agent with the same id says TASKGATE-VERDICT: review PASS."
gate "$R2" "git commit -m x";               expect BLOCK "the hand-back only excuses the one stop that follows it" $?
verdict stop taskgate:review "$R2" "$(report review PASS "$R2")"
cp "$(git -C "$R2" rev-parse --absolute-git-dir)/taskgate/verdicts/$T.verify.json" "$WORK/verify.bak"
cp "$WORK/verify.bak" "$(git -C "$R2" rev-parse --absolute-git-dir)/taskgate/verdicts/$T.review.json"
gate "$R2" "git commit -m x";               expect BLOCK "review record that holds a verify verdict" $?
verdict stop taskgate:review "$R2" "$(report review PASS "$R2")"

echo "5c. What counts as a clean working tree / 什么算干净的工作区"
R4="$(new_repo rename)"
git -C "$R4" mv a.txt b.txt
both_pass "$R4"
gate "$R4" "git commit -m x";               expect ALLOW "staged rename, nothing else on disk" $?
R5="$(new_repo hidden)"
echo "other" >"$R5/c.txt"
git -C "$R5" add c.txt
git -C "$R5" commit -q -m "add c"
echo "two" >>"$R5/a.txt"
git -C "$R5" add a.txt
git -C "$R5" update-index --skip-worktree c.txt
echo "edited on disk, hidden from git status" >>"$R5/c.txt"
both_pass "$R5"
gate "$R5" "git commit -m x";               expect BLOCK "PASS while a skip-worktree file differs on disk" $?

echo "6. When the gate cannot be sure, it blocks / 闸门拿不准的时候一律拦"
printf 'not json' | "$PY" "$GATE" 2>"$WORK/stderr";   expect BLOCK "hook input is not JSON" $?
printf '' | "$PY" "$GATE" 2>"$WORK/stderr";           expect BLOCK "hook input is empty" $?
printf '{"tool_name": "Bash"}' | "$PY" "$GATE" 2>"$WORK/stderr"
expect BLOCK "hook input has no command" $?
gate "$R2" 'git commit -m "unterminated';   expect BLOCK "command the gate cannot parse" $?
gate "$R2" "GIT_INDEX_FILE=/tmp/i git commit -m x"
expect BLOCK "GIT_INDEX_FILE override" $?
gate "$R2" 'cd "$SOMEWHERE" && git commit -m x'
expect BLOCK "directory the gate cannot work out" $?
mkdir -p "$WORK/plain"
gate "$WORK/plain" "git commit -m x";       expect BLOCK "commit outside any repository" $?
VERDICTS="$(git -C "$R2" rev-parse --absolute-git-dir)/taskgate/verdicts"
cp "$VERDICTS/$T.review.json" "$WORK/review.bak"
echo "{broken" >"$VERDICTS/$T.review.json"
gate "$R2" "git commit -m x";               expect BLOCK "verdict record is corrupt" $?
cp "$WORK/review.bak" "$VERDICTS/$T.review.json"
gate "$R2" "git commit -m x";               expect ALLOW "record restored" $?
# git is missing from PATH: the gate cannot inspect the repository, so it blocks.
# PATH 里没有 git：闸门看不了仓库，所以拦。
PYBIN="$(command -v "$PY")"
"$PY" -c 'import json, sys
print(json.dumps({"tool_name": "Bash", "cwd": sys.argv[1], "tool_input": {"command": "git commit -m x"}}))' "$R2" |
  PATH="$WORK/empty-path" "$PYBIN" "$GATE" 2>"$WORK/stderr"
expect BLOCK "git not found on PATH" $?

echo "7. Per-repository switch in .taskgate/config.json / 每个仓库在 .taskgate/config.json 里的开关"
R3="$(new_repo config)"
mkdir -p "$R3/.taskgate"
echo '{"gate": {"enabled": true}}' >"$R3/.taskgate/config.json"
gate "$R3" "git commit -m x";               expect BLOCK "gate enabled, no verdicts" $?
echo '{"gate": {"enabled": false}}' >"$R3/.taskgate/config.json"
gate "$R3" "git commit -m x";               expect ALLOW "gate switched off for this repository" $?
echo '{"gate": ' >"$R3/.taskgate/config.json"
gate "$R3" "git commit -m x";               expect BLOCK "config file is not valid JSON" $?
echo '{"gate": {"enabled": "no"}}' >"$R3/.taskgate/config.json"
gate "$R3" "git commit -m x";               expect BLOCK "gate.enabled is not true or false" $?

echo "8. After the commit: was the reviewed tree the one committed? / 提交之后：提交的是不是审过的那棵树"
R6="$(new_repo plain-commit)"
both_pass "$R6"
gate "$R6" "git commit -m x";               expect ALLOW "gate allows the commit" $?
post "$R6" "git commit -m x";               expect_post QUIET "allowed but the commit never ran" $?
gate "$R6" "git commit -m x" >/dev/null 2>&1
git -C "$R6" commit -q -m "x"
post "$R6" "git commit -m x";               expect_post QUIET "committed tree is the reviewed tree" $?
post "$R6" "git status";                    expect_post QUIET "a command that is not a commit" $?
R7="$(new_repo restaging-hook)"
printf '#!/bin/sh\necho "reformatted by a hook" >>a.txt\ngit add a.txt\n' >"$R7/.git/hooks/pre-commit"
chmod +x "$R7/.git/hooks/pre-commit"
both_pass "$R7"
gate "$R7" "git commit -m x";               expect ALLOW "gate allows the commit" $?
git -C "$R7" commit -q -m "x"
post "$R7" "git commit -m x";               expect_post WARN "a pre-commit hook staged more before committing" $?
post "$R7" "git commit -m x";               expect_post QUIET "the warning is given once" $?
printf 'not json' | "$PY" "$POST" 2>"$WORK/stderr"
expect_post QUIET "post-commit check never fails on bad input" $?

echo
echo "walkthrough: $pass as expected, $fail wrong"
[ "$fail" -eq 0 ]
