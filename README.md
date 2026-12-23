# taskgate

A Claude Code plugin that runs a development task through a fixed flow and refuses to commit until the
change has been reviewed and verified.

It has three parts:

- **A task controller** (`/taskgate:task`). It sizes each task as small, medium or large and dispatches
  the right subagents for that size.
- **Seven subagents**, each with one job, a stated input and output format, and only the tools that job
  needs: `implement`, `review`, `verify`, `docs`, `fact-check`, `summarize`, `tracking`.
- **A commit gate.** A hook that blocks `git commit` unless the staged content has a recorded review PASS
  and a recorded verify PASS. If the hook itself fails, the commit is blocked. Two small companion hooks
  record the verdicts and check, after a commit, that what was committed is what was reviewed.

A record of its first real use, including what it did not catch: [docs/CASE-STUDY.md](docs/CASE-STUDY.md).

[中文说明见下方](#taskgate-中文)

## Flow

```mermaid
flowchart TD
    U([You: /taskgate:task ...]) --> S{Controller sizes the task}
    S -->|small| I[implement<br/>writes code and tests, stages, hands back READY]
    S -->|medium| T[tracking opens the ledger] --> I
    S -->|large| P[Plan approved by you,<br/>split into lanes] --> T
    I --> D{Docs or comments<br/>changed?}
    D -->|yes| X[docs / fact-check]
    D -->|no| R
    X --> R
    subgraph parallel [Same staged tree, in parallel]
        R[review<br/>reads the staged diff]
        V[verify<br/>runs your checks]
    end
    I --> V
    R --> Q{Both PASS?}
    V --> Q
    Q -->|no| F[implement fixes the findings] --> R
    F --> V
    Q -->|yes| C[git commit]
    C --> G{{Commit gate hook:<br/>review PASS and verify PASS<br/>recorded for this exact tree?}}
    G -->|yes| OK([Commit goes through])
    G -->|no, or any error| B([Blocked, with the reason])
```

## Install

Requirements: Claude Code 2.1.295 or later, `git`, and `python3` (3.8 or later) on your `PATH`. macOS or
Linux.

In Claude Code:

```
/plugin marketplace add yfbyek/taskgate
/plugin install taskgate@taskgate
```

Or from a shell, installing for one project only:

```
claude plugin marketplace add yfbyek/taskgate
claude plugin install taskgate@taskgate --scope project
```

The gate checks commits in every repository where the plugin is enabled, so installing it per project is
the easiest way to choose where it applies. To try it without installing, clone this repository and start
Claude Code with `claude --plugin-dir /path/to/taskgate`.

## Five-minute quick start

1. **Add the configuration.** In your project, copy one of the [examples](examples/) and commit it from
   your own terminal:

   ```
   mkdir -p .taskgate
   cp /path/to/taskgate/examples/go/config.json .taskgate/config.json
   cp /path/to/taskgate/examples/go/rules.md    .taskgate/rules.md
   echo ".taskgate/tasks/" >> .gitignore
   git add .taskgate .gitignore && git commit -m "chore: add taskgate config"
   ```

   Open `.taskgate/config.json` and make `checks` the commands that must pass before a commit in your
   project. If you skip this step, the controller offers to do it the first time you run a task.

2. **Run a task.** In Claude Code:

   ```
   /taskgate:task Reject orders with no items: return 400 with code EMPTY_ORDER, with a test
   ```

   The controller tells you the size it chose and why, then dispatches `implement`. You get back a READY
   block with the staged tree hash and the real output of your checks.

3. **Watch review and verify.** The controller dispatches both on the staged change. `review` grades each
   finding; `verify` runs your checks and confirms that what was tested is what is staged. Each ends with
   a verdict line, and a hook records it.

4. **Commit.** When both passed, the controller asks you, then runs `git commit`. The gate finds both
   verdicts for the staged tree and lets it through.

5. **See the gate block.** Stage any change and ask Claude to commit it straight away. You will see:

   ```
   taskgate: commit blocked / 提交被拦下
     repository: /home/dev/src/shop
     staged tree: ef85acc2df8122d1910309d9955ef0ff6f241907
     - review: no verdict recorded for this tree
     - verify: no verdict recorded for this tree
   What to do: stage the change, then dispatch the taskgate:review and taskgate:verify subagents on it. ...
   ```

To see every case the gate handles without involving Claude at all, run `tests/walkthrough.sh` in a clone
of this repository.

## How the commit gate decides

The gate runs before every Bash call Claude makes. In order:

1. The command contains no `git commit`: **allow**.
2. The commit would record something other than the staged tree, or the gate cannot be sure what will be
   staged when it runs: **block**. This covers:
   - `git commit -a`, `git commit <path>`, `--patch`, `--interactive`, `--include`, `--only`, and a
     commit run through `xargs` or `find -exec`;
   - any other command before the commit in the same Bash call (`cd` and read-only commands such as
     `git status` are fine), and a commit inside a loop, in the background, or in a `trap`;
   - `GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE`, `GIT_CONFIG*`, `--git-dir`, `--work-tree`, `--bare`,
     and anything that changes which configuration git reads: `HOME`, `XDG_CONFIG_HOME`, `PATH`,
     `-c include.path=...`;
   - a directory that depends on a variable, a command substitution, or a `cd` that may not run (after
     `||`, or inside `if`, a loop, `case` or a function);
   - an unquoted `$VAR`, `$(...)` or glob among the commit's arguments, which the shell may split into
     options, and an expansion inside an option itself (`-m "$MSG"` is fine; `-m $MSG` and `"-${X}m"`
     are not);
   - a command it cannot read reliably: unbalanced quotes, a shell fed its script on stdin, `env -S`, a
     program name or git subcommand held in a variable, a wrapper program it does not know, a git alias
     that runs a shell command, and a git alias used after the same call changed git configuration or
     wrote a file.
3. The repository has `"gate": {"enabled": false}` in `.taskgate/config.json`: **allow**.
4. It computes the hash of the staged tree (`git write-tree`) and looks for two records for exactly that
   hash, a review PASS and a verify PASS. Both there: **allow**.
5. Anything else: **block**. That includes a missing verdict, a FAIL, a record or config file that cannot
   be read, a directory that is not a repository, and any error in the gate itself.

Where the verdicts come from: when a `taskgate:review` or `taskgate:verify` subagent hands back, a second
hook reads the verdict line at the end of its report and records it, but only if Claude Code reports that
agent type, the line is the last line of the report and in the exact form, the tree hash on it equals
`git write-tree` at that moment, and (for a PASS) the working tree matches the staged tree, with no
unstaged edits, no untracked files and no files hidden from `git status`. The implement agent and the
controller cannot record a verdict by printing the same line. A report that mentions a verdict but does
not end in a valid one cancels that agent's earlier PASS for the staged tree.

After the commit: git's own hooks (pre-commit, for example) run after the gate has looked, and some of
them re-stage files. A third hook runs after each Bash call and compares the tree that was committed with
the tree the gate allowed. If they differ it tells Claude, which is instructed to tell you and to leave
the commit alone. It cannot prevent or undo the commit.

Records are keyed by tree hash and kept inside the git directory (`.git/taskgate/`), so they are never
committed. Staging anything changes the hash, and the old verdicts no longer apply. A local log of every
gate decision and every verdict is at `.git/taskgate/log.jsonl`.

Failing closed: the script exits with the blocking code on any exception, and the hook is declared with
`"onFailure": "block"`, so a script that cannot start, crashes or times out also blocks.

## Customizing

| What | Where |
| --- | --- |
| The commands that must pass before a commit | `checks` in `.taskgate/config.json` |
| Language and framework rules that implement follows and review enforces | `.taskgate/rules.md` |
| The line counts that separate small, medium and large | `sizing` in `.taskgate/config.json` |
| Switching the gate off for one repository | `"gate": {"enabled": false}` in `.taskgate/config.json` |
| Where the gate applies | Install the plugin with `--scope project` only where you want it |

Two example configurations are included: [Go](examples/go/) and [TypeScript](examples/typescript/). The
fields are described in [examples/README.md](examples/README.md). For another language, start from either
and replace the commands and the rules.

The subagent definitions are in [agents/](agents/). You can copy one into your project's `.claude/agents/`
to change it, with one exception: verdicts are recorded only for the plugin's own `taskgate:review` and
`taskgate:verify`, so a copied review or verify agent cannot open the gate. Change how those two judge a
change through `rules.md` and `checks`.

## Limits

- **It only sees Claude's Bash calls.** A commit you make in your own terminal, in an IDE, or through
  another tool is not checked. That is also the way out when you need one.
- **It is a guardrail, not a security boundary.** It stops an agent that forgets or hurries. It does not
  stop one that sets out to get around it: a commit made inside a script or a Makefile target, or by a
  command put together from pieces so that the words `git` and `commit` never appear, is not seen,
  and the verdict records are ordinary files that could be written by hand. The block message tells Claude
  not to do either.
- **Only `git commit` is gated.** `git merge`, `cherry-pick`, `revert`, `rebase` and `am` create commits
  without passing the gate.
- **Git hooks that re-stage files are caught late.** If a pre-commit hook changes what is staged
  (lint-staged and similar tools do), the commit holds content that was not reviewed. taskgate notices
  and warns after the commit; it does not stop it.
- **It reads shell commands with its own small parser.** The parser is checked against real bash in the
  tests, but it is not a shell. What it cannot read with confidence it blocks, so an unusual but harmless
  command line that mentions `git` and `commit` can be refused; run the commit as a plain command.
- **Known gaps in that parser.** Automated reviews of the gate found command forms it does not see. Each
  takes deliberate setup, so they are listed here and not handled. Most plant a git alias that means
  `commit` and then use it through an indirection in the same call: `env -S` with an alias, a variable
  such as `HOME=` in front of `bash -c`, a redirection attached to a `( )` group, a target path such as
  `/dev/../...`, `--exec-path`, a `git config` option whose value reads like a subcommand, or one alias
  defined in both the `alias.<name>` and the `alias.<name>.command` form. The other is a program name
  held in a variable behind `xargs`.
- **A PASS is a model's judgement.** `review` can miss things. `verify` runs the checks you configured and
  nothing more; with weak checks, a PASS means little.
- **It is slow for small fixes.** Every change to what is staged needs both agents again, so a one-line
  fix after review costs two more subagent runs.
- **It is strict about the working tree.** A PASS is not recorded while there are unstaged edits or
  untracked files, so checks that leave files behind need those paths in `.gitignore`. A commit must be a
  Bash call of its own.
- **It adds a little time to every Bash call.** Two Python processes start per call, one before and one
  after; each took 30 to 90 ms on the development machine.
- **Every commit is gated, including documentation-only ones.** There are no per-path exemptions.
- **`python3` is required.** Without it the hook cannot start, and because it fails closed, every Bash
  call is blocked until you install Python or disable the plugin.
- **Older Claude Code fails open on a crash.** Before 2.1.295 the `onFailure` setting is not available;
  the script's own error handling still blocks, but a hook that cannot start does not.
- **Tested narrowly.** Developed on macOS with Claude Code 2.1.333 and Python 3.9 and 3.15. The CI
  configuration also runs the tests on Linux. Windows is untested.

## Development

```
python3 -m unittest discover -s tests -p 'test_*.py'   # command parsing, real-shell check, plugin files
tests/walkthrough.sh                                   # the gate, scenario by scenario
claude plugin validate . --strict                      # manifest and layout
```

`tests/walkthrough.sh` builds throwaway repositories and feeds the hooks the same JSON Claude Code sends
them. It prints one line per scenario with what the gate did, and exits non-zero if any scenario came out
wrong. `tests/test_real_shell.py` goes one step further: for each command the gate allows, it runs the
command with real bash and git and checks that the commit holds exactly the reviewed tree.

## License

[MIT](LICENSE)

---

# taskgate 中文

一个 Claude Code 插件：让开发任务走固定流程，改动没有经过审查和核对之前不允许提交。

由三部分组成：

- **任务控制器**（`/taskgate:task`）。给每个任务定档（小、中、大），按档位分派合适的 subagent。
- **七个 subagent**，各管一件事，输入输出格式写明，只给这件事需要的工具：`implement`、`review`、`verify`、
  `docs`、`fact-check`、`summarize`、`tracking`。
- **提交闸门**。一个 hook：暂存的内容没有 review 通过和 verify 通过两条记录时，拦下 `git commit`。hook 自己出错时
  也拦。另有两个配套的小 hook：一个记录结论，一个在提交之后核对提交的是不是审过的内容。

第一次真实使用的记录（包括它没抓到的）：[docs/CASE-STUDY.md](docs/CASE-STUDY.md)，文末有中文摘要。

## 流程

见上方的流程图。文字版：

1. 你运行 `/taskgate:task <要做的事>`，控制器定档并说明理由。
2. 中档先由 `tracking` 建台账；大档先写计划请你确认，再拆成几条线，每条线单独走下面的流程。
3. `implement` 写代码和测试、暂存、交回 READY 块。
4. 文档或注释有成批改动时，派 `docs`、`fact-check`。
5. `review` 和 `verify` 对同一棵暂存树并行工作：前者读暂存的 diff，后者跑你配置的检查。
6. 有一个不通过，就让 `implement` 照发现的问题修改，然后两个都重跑。
7. 两个都通过后执行 `git commit`。闸门核对这棵树确实有两条通过记录，有就放行；没有，或者出了任何错，就拦下并说明原因。

## 安装

要求：Claude Code 2.1.295 以上，`PATH` 里有 `git` 和 `python3`（3.8 以上）。macOS 或 Linux。

在 Claude Code 里：

```
/plugin marketplace add yfbyek/taskgate
/plugin install taskgate@taskgate
```

或者在 shell 里，只给一个项目装：

```
claude plugin marketplace add yfbyek/taskgate
claude plugin install taskgate@taskgate --scope project
```

插件在哪个仓库启用，闸门就检查哪个仓库的提交，所以按项目安装是选择生效范围最简单的办法。不安装先试用：克隆本仓库，
用 `claude --plugin-dir /path/to/taskgate` 启动 Claude Code。

## 5 分钟快速上手

1. **加配置。** 在你的项目里复制一份[示例](examples/)，并在自己的终端里提交：

   ```
   mkdir -p .taskgate
   cp /path/to/taskgate/examples/go/config.json .taskgate/config.json
   cp /path/to/taskgate/examples/go/rules.md    .taskgate/rules.md
   echo ".taskgate/tasks/" >> .gitignore
   git add .taskgate .gitignore && git commit -m "chore: add taskgate config"
   ```

   打开 `.taskgate/config.json`，把 `checks` 改成你的项目提交前必须通过的命令。跳过这一步也行，第一次运行任务时
   控制器会提出帮你做。

2. **跑一个任务。** 在 Claude Code 里：

   ```
   /taskgate:task 没有商品的订单要拒绝：返回 400 和错误码 EMPTY_ORDER，带测试
   ```

   控制器告诉你定的档位和理由，然后派 `implement`。交回的 READY 块里有暂存树哈希和检查的真实输出。

3. **看 review 和 verify。** 控制器对暂存的改动同时派出两者。`review` 给每条发现定级；`verify` 跑你的检查，并确认
   测的就是暂存的内容。两者的报告都以一行结论结尾，由 hook 记录。

4. **提交。** 两个都通过后，控制器先问你，再执行 `git commit`。闸门查到这棵暂存树的两条结论，放行。

5. **看闸门拦截。** 随便暂存一处改动，直接让 Claude 提交，会看到上面英文部分第 5 步那段提示：被拦下，
   并列出缺哪条结论。

想不经过 Claude 看闸门处理的全部情况，在本仓库的克隆里运行 `tests/walkthrough.sh`。

## 提交闸门怎么判断

闸门在 Claude 每次调用 Bash 之前运行，依次判断：

1. 命令里没有 `git commit`：**放行**。
2. 提交的不是暂存树，或者闸门无法确定提交执行时暂存的是什么：**拦**。包括：
   - `git commit -a`、`git commit <路径>`、`--patch`、`--interactive`、`--include`、`--only`，以及经 `xargs`、
     `find -exec` 运行的提交；
   - 同一次 Bash 调用里提交之前还有别的命令（`cd` 和 `git status` 这类只读命令除外），以及写在循环里、后台里、
     `trap` 里的提交；
   - `GIT_DIR`、`GIT_WORK_TREE`、`GIT_INDEX_FILE`、`GIT_CONFIG*`、`--git-dir`、`--work-tree`、`--bare`，以及会改变
     git 读哪份配置的写法：`HOME`、`XDG_CONFIG_HOME`、`PATH`、`-c include.path=...`；
   - 目录取决于变量、命令替换，或者一个不一定会执行的 `cd`（在 `||` 后面，或者在 `if`、循环、`case`、函数里）；
   - 提交的参数里有不带引号的 `$VAR`、`$(...)` 或通配符，shell 可能把它拆成选项；以及选项本身里有展开
     （`-m "$MSG"` 可以，`-m $MSG` 和 `"-${X}m"` 不行）；
   - 它读不准的命令：引号不配对、从 stdin 读脚本的 shell、`env -S`、程序名或 git 子命令放在变量里、不认识的包装
     程序、会执行 shell 命令的 git 别名，以及同一次调用里改过 git 配置或写过文件之后再用的 git 别名。
3. 仓库在 `.taskgate/config.json` 里写了 `"gate": {"enabled": false}`：**放行**。
4. 计算暂存树的哈希（`git write-tree`），查这个哈希有没有 review PASS 和 verify PASS 两条记录。都有：**放行**。
5. 其余情况：**拦**。包括缺结论、结论是 FAIL、记录或配置文件读不了、目录不是仓库，以及闸门自身的任何错误。

结论从哪来：`taskgate:review` 或 `taskgate:verify` 交回时，另一个 hook 读报告末尾的结论行并记录，条件是 Claude Code
报告的 agent 类型对得上、这一行是报告的最后一行且格式完全符合、行里的树哈希等于当时的 `git write-tree`，而且
（PASS 时）工作区和暂存树一致：没有未暂存的改动、没有未跟踪的文件、没有 `git status` 看不到的改动。implement 和
控制器打印同样的一行，记不上结论。报告提到了结论却不是以合格的结论结尾时，这个 agent 之前对当前暂存树的 PASS 作废。

提交之后：git 自己的钩子（例如 pre-commit）在闸门检查之后才运行，其中有些会重新暂存文件。第三个 hook 在每次 Bash
调用之后运行，比较提交的树和闸门放行的树。两者不一样时它会告诉 Claude，而 Claude 被要求转告你、不动这次提交。
它既拦不住也撤销不了这次提交。

记录按树哈希存放在 git 目录里（`.git/taskgate/`），不会被提交。暂存任何东西哈希都会变，旧结论随之失效。每次闸门的
决定和每条结论都记在本地日志 `.git/taskgate/log.jsonl`。

出错默认阻止：脚本遇到任何异常都以拦截的退出码结束；hook 声明了 `"onFailure": "block"`，所以脚本启动不了、崩溃或
超时时同样拦。

## 如何自定义

| 要改什么 | 在哪改 |
| --- | --- |
| 提交前必须通过的命令 | `.taskgate/config.json` 的 `checks` |
| implement 遵守、review 执行的语言和框架规则 | `.taskgate/rules.md` |
| 区分小、中、大档的行数 | `.taskgate/config.json` 的 `sizing` |
| 在某个仓库关掉闸门 | `.taskgate/config.json` 里写 `"gate": {"enabled": false}` |
| 闸门在哪些仓库生效 | 安装时用 `--scope project`，只装在需要的项目 |

附带两份示例配置：[Go](examples/go/) 和 [TypeScript](examples/typescript/)，字段说明在
[examples/README.md](examples/README.md)。其他语言从任意一份开始，换掉命令和规则。

subagent 的定义在 [agents/](agents/)。可以把某一个复制到项目的 `.claude/agents/` 里修改，但有一个例外：只有插件自带的
`taskgate:review` 和 `taskgate:verify` 的结论会被记录，复制出来的 review 或 verify 打不开闸门。要改变这两个的判断
标准，改 `rules.md` 和 `checks`。

## 局限

- **只看得到 Claude 的 Bash 调用。** 你在自己的终端、IDE 或别的工具里做的提交不受检查。需要绕开时这也是出口。
- **是护栏，不是安全边界。** 它拦得住忘了或赶进度的 agent，拦不住存心绕过的：藏在脚本或 Makefile 目标里的提交，
  或者用零碎片段拼出来、全程不出现 `git` 和 `commit` 这两个词的命令，它看不见；结论记录是普通文件，可以手写。
  拦截提示里会告诉 Claude 两样都不要做。
- **只管 `git commit`。** `git merge`、`cherry-pick`、`revert`、`rebase`、`am` 产生的提交不过闸门。
- **会重新暂存文件的 git 钩子只能事后发现。** pre-commit 钩子改了暂存区（lint-staged 这类工具会这样做）时，提交里
  就有没审过的内容。taskgate 在提交之后发现并警告，但拦不住。
- **它用自己写的小解析器读 shell 命令。** 测试里拿真实的 bash 对照过，但它不是 shell。读不准的它就拦，所以少见但
  无害、又提到 `git` 和 `commit` 的命令行可能被拒绝；把提交单独写成一条普通命令即可。
- **这个解析器已知的缺口。** 对闸门做的自动审查找到了一些它看不见的写法。每一种都需要刻意布置，所以只列在这里，
  没有处理。大多数是先埋一个等于 `commit` 的 git 别名，再在同一次调用里绕个弯去用它：`env -S` 配别名、
  `bash -c` 前面加 `HOME=` 这类变量、重定向挂在 `( )` 括号组上、目标路径写成 `/dev/../...`、`--exec-path`、
  `git config` 某个选项的值看起来像子命令，或者同一个别名同时用 `alias.<name>` 和 `alias.<name>.command`
  两种写法定义。另一种是把程序名放在变量里再交给 `xargs`。
- **PASS 是模型的判断。** `review` 会漏。`verify` 只跑你配置的检查；检查弱，PASS 就没多少分量。
- **小修改很慢。** 暂存内容每变一次，两个 agent 都要重跑，审查后改一行也要多跑两个 subagent。
- **对工作区要求严。** 有未暂存的改动或未跟踪的文件时不记录 PASS，所以会留下文件的检查要把那些路径加进
  `.gitignore`。提交必须单独一次 Bash 调用。
- **每次 Bash 调用都会多花一点时间。** 每次调用前后各启动一个 Python 进程，在开发机上每个耗时 30 到 90 毫秒。
- **所有提交都过闸门，只改文档的也一样。** 没有按路径豁免。
- **需要 `python3`。** 没有它 hook 启动不了；因为出错默认阻止，所有 Bash 调用都会被拦，直到装上 Python 或停用插件。
- **旧版 Claude Code 在崩溃时会放行。** 2.1.295 之前没有 `onFailure` 设置；脚本自己的错误处理仍然会拦，但 hook
  启动不了时拦不住。
- **测试范围窄。** 在 macOS、Claude Code 2.1.333、Python 3.9 和 3.15 上开发。CI 配置里也会在 Linux 上跑测试。
  Windows 没有测过。

## 开发

```
python3 -m unittest discover -s tests -p 'test_*.py'   # 命令解析、真实 shell 对照、插件文件
tests/walkthrough.sh                                   # 闸门，逐个场景
claude plugin validate . --strict                      # 清单和目录结构
```

`tests/walkthrough.sh` 会建一次性的仓库，把 Claude Code 发给 hook 的同样的 JSON 喂给它们。每个场景打印一行闸门的
实际行为，有任何一个不符合预期就以非零退出。`tests/test_real_shell.py` 更进一步：闸门放行的每条命令，它都用真实的
bash 和 git 执行一遍，检查提交的正好是审过的那棵树。

## 许可证

[MIT](LICENSE)
