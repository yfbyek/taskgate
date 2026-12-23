# The commit gate

The gate is a hook that runs before every Bash call. It lets everything through except a `git commit`
that it cannot tie to a review PASS and a verify PASS.

## How it decides

1. The command contains no `git commit`: allow.
2. The commit would record something other than the staged tree, or the gate cannot be sure what the
   staged tree will be when the commit runs: block. That covers:
   - `git commit -a`, `git commit <path>`, `--patch`, `--interactive`, `--include`, `--only`,
     `--pathspec-from-file`, and a commit run through `xargs` or `find -exec`, which append paths;
   - any other command before the commit in the same Bash call (`cd` and read-only commands such as
     `git status` are fine), because the gate looks at the staged tree before the call starts; the same
     goes for a commit inside a loop, in the background (`&`) or in a `trap`;
   - `GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE`, `GIT_CONFIG*`, `--git-dir`, `--work-tree`, `--bare`,
     `--config-env`, and anything that changes which configuration git reads: `HOME`, `XDG_CONFIG_HOME`,
     `PATH`, `-c include.path=...`;
   - a directory that depends on a variable, a command substitution, or a `cd` that may not run
     (after `||`, or inside `if`, a loop, `case` or a function);
   - an unquoted `$VAR`, `$(...)` or glob among the commit's arguments, since the shell may split it
     into options, and an expansion inside an option itself (write `-m "$MSG"`, not `-m $MSG` and not
     `"-${X}m"`);
   - a command the gate cannot read reliably: unbalanced quotes, a shell fed its script on stdin,
     `env -S`, a program name or git subcommand held in a variable, a wrapper program it does not know,
     a git alias that runs a shell command, and a git alias used after the same call changed git
     configuration or wrote a file (use plain `git commit`, not an alias).
3. The repository has `"gate": {"enabled": false}` in `.taskgate/config.json`: allow.
4. The gate takes the hash of the staged tree (`git write-tree`) and looks for two records for exactly
   that hash: review PASS and verify PASS. Both present: allow.
5. Anything else: block. That includes a missing record, a FAIL, a record or config file that cannot be
   read, a directory that is not a git repository, and any error inside the gate itself.

## Where verdicts come from

When `taskgate:review` or `taskgate:verify` hands back, a second hook reads the verdict line at the end
of the report and records it, but only if:

- Claude Code reports the agent as `taskgate:review` or `taskgate:verify`, and the line names the same
  kind;
- the line is the last line of the report and is in the exact form (a quoted line, or a line with
  anything after it, does not count);
- the tree hash on the line equals `git write-tree` at that moment;
- for a PASS, the working tree matches the staged tree: no unstaged edits, no untracked files, and no
  files flagged assume-unchanged or skip-worktree (the ledger under `.taskgate/tasks/` is exempt).

If the report mentions a verdict but does not end in a valid one, the agent's earlier PASS for the staged
tree is cancelled: its latest word on that tree is not a PASS.

Records are keyed by tree hash and live inside the git directory, so they are never committed. Staging
any change produces a new hash, for which no records exist. That is why every fix needs both agents again.

## After the commit

The gate looks before `git commit` runs. A git hook such as pre-commit can still change what is staged
between that look and the commit; formatters that re-stage files do this. A third hook runs after each
Bash call: when a commit was made and its tree is not the one the gate allowed, it tells you so. It cannot
undo the commit. When you see that warning, tell the user straight away, and do not amend, reset or push
on your own.

## When a commit is blocked

The block message names the staged tree and says which verdict is missing or failed, and whether a
verdict was offered but refused, with the reason. Then:

| Message says | Do this |
| --- | --- |
| no verdict recorded for this tree | Dispatch the missing agent on what is staged now |
| FAIL recorded for this tree | Send the findings to `taskgate:implement`, then run review and verify again |
| the last verdict was not recorded: the working tree differs | Stage or remove the listed files (or add generated files to `.gitignore`), then run the agent again |
| the last verdict was not recorded: the verdict names tree X but the staged tree is Y | Something was staged after the agent looked. Run the agent again |
| the last verdict was not recorded: its verdict line is not in the required form, or is not the last line | Run the agent again; its report must end with the verdict line and nothing after it |
| another command runs before `git commit` | Run `git commit` as its own Bash call |
| `git commit -a` / `<path>` | Stage what you mean to commit, get verdicts, then plain `git commit` |
| the gate could not finish its check | Read the error. Do not retry in a different form; tell the user |

Do not write files under the git directory's `taskgate/` folder, do not switch the gate off in the
config, and do not commit through a script, an alias or another tool to get past a block. If the block is
wrong, the user decides what to do about it.

## 中文说明

闸门是每次 Bash 调用前运行的 hook：不是 `git commit` 的一律放行；`git commit` 要么提交的不是暂存树（`-a`、带路径、
`--patch`、经 `xargs` 调用等）、要么同一次调用里前面还有别的命令（或者提交在循环、后台、`trap` 里）、要么判断不出仓库
或读不懂命令（选项里有展开、程序名放在变量里、`env -S`、同一次调用里改过配置或写过文件之后再用别名等），直接拦；仓库在配置里关了闸门则放行；否则取暂存树哈希，查这个哈希有没有 review PASS 和 verify PASS
两条记录，都有才放行，其余全拦，包括闸门自己出错。
结论由另一个 hook 在 review、verify 交回时记录：agent 类型要对、结论行必须是报告最后一行且格式完全符合、行里的树哈希
要等于当时的暂存树、PASS 还要求工作区和暂存树一致。报告提到了结论却不是以合格的结论结尾时，这个 agent 之前对当前暂存树
记下的 PASS 作废。记录按树哈希存在 git 目录里，暂存内容一变哈希就变，所以每次修改后两个 agent 都要重跑。
提交之后还有第三个 hook 核对：如果 pre-commit 这类 git 钩子在闸门检查之后改了暂存区，提交的树和放行的树不一样，
它会发出警告；这时马上告诉用户，不要自己 amend、reset 或 push。
被拦时照提示办，不手写记录、不关闸门、不绕路提交；觉得拦错了交给用户决定。
