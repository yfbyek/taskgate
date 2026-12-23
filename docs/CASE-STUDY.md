# Case study: three tasks, one afternoon

The first real run of taskgate: three tasks on `arena-exchange`, a Go and TypeScript exchange demo, on
23 December 2026. Every statement comes from the commits on branch `taskgate-trial`, the gate's log
(`.git/taskgate/log.jsonl`), the task ledgers (`.taskgate/tasks/`) or the session transcript. Times are
UTC.

## The run

| Task | Commit | Change | Review and verify rounds |
| --- | --- | --- | --- |
| Unit tests for `fmtTime` that pass in any timezone | `3b1045c` | 1 file, +135 −2 | 2 |
| Optional `?limit=` on `GET /v1/orders` | `d7ad3ff` | 8 files, +212 −9 | 1 |
| `GET /healthz` that pings MySQL | `fc97406` | 9 files, +381 −19 | 2 |

The three prompts were given between 06:10 and 06:14. The controller asked how to order them, because
tasks sharing one staging area would mix their verdicts. The answer: one after another, in one working
tree. The last commit landed at 07:39: 89 minutes and 32 subagent runs (6 implement, 5 review, 5 verify,
3 docs, 1 fact-check, 12 tracking).

## One task end to end: `/healthz`

1. **Sizing.** Medium: a new public endpoint, a compose change and a spec update. Before dispatching,
   the controller asked which error code the 503 should carry. Answer: a new one, `DB_UNAVAILABLE`.
2. **Implement.** It handed back a staged tree of 7 files, the five configured checks at exit 0, and
   five open questions. The controller settled them, recorded each as "controller default, not a user
   decision", and sent one back for a one-line fix.
3. **Docs.** The docs agent updated the tech spec and one tutorial page. Staged tree `4d51e6e`, 9 files.
4. **Verdicts.** Verify PASS at 07:14:33 and review PASS at 07:24:00, both for `4d51e6e`. A fact-check of
   the staged diff ran alongside.
5. **Fix.** The fact-check flagged two comments. The owner chose to fix them first. That changed
   the staged tree to `fc8d02e`, so both agents ran again: verify PASS at 07:34:57, review PASS at
   07:39:00.
6. **Commit.** `git commit` at 07:39:05. The gate log says `"decision": "allow", "missing": []`, then
   `"event": "post-commit", "result": "match"`: the committed tree is the reviewed tree.
   `git rev-parse fc97406^{tree}` prints `fc8d02e2…`.

## What review, fact-check and verify caught

No behaviour bug. Verify passed all five times, and all five review verdicts were PASS. What the
agents did find:

**A comment the reviewer disproved by experiment** (`fmtTime`). A test comment said a precondition test
"fails first and says why, instead of the table below failing with confusing times". The reviewer ran the
suite under Vitest's `threads` pool: 16 tests failed, the table rows among them. The fix:

```diff
-      // copy of the environment). This test then fails first and says why, instead of the table below
-      // failing with confusing times.
+      // copy of the environment). This test then fails first and says why. The table rows below fail too,
+      // but they only show two different times, which does not tell you the reason.
```

**A gap between the owner's decision and the code** (`?limit=`). The owner had said: when present, an
integer in 1..200, anything else is 400. The staged code treated an empty `?limit=` as absent. The
reviewer graded this `owner-decision` with three options. The commit waited about four minutes for the
answer: keep it. No diff.

**Two comments that claimed too much** (`/healthz`). The fact-check agent checked 45 claims in the staged
diff: 42 true, 2 imprecise, 1 unverifiable. Two were in this change. "A ping on a healthy pool takes a
few milliseconds": it measured a median of 0.29 ms, and the comment now says "about a millisecond or
less". Docker "kills" the probe: nothing in the repository establishes that, and the comment now says
the probe runs "out of time". The fix is the 8-line difference between trees `4d51e6e` and `fc8d02e`.

The reviewers also reported four problems that predate these changes. They were graded
`not-this-change` and left as follow-ups.

## What the gate blocked

Nothing. The log holds three gate decisions, all `allow`, and no `block`.

What the tree key did do: two pairs of PASS verdicts stopped counting. Trees `adf6338` (`fmtTime`) and
`4d51e6e` (`/healthz`) each had both verdicts, and each was then changed by a comment-only fix of 3 and
8 lines. A verdict is stored under the hash of the staged tree, so the new trees had none. The
controller ran both agents again instead of trying to commit, so the hook never had to refuse. Its
refusals are exercised only by the plugin's own tests (`tests/walkthrough.sh`).

## Limits

- **Small sample, no comparison.** Three tasks, one repository, one afternoon, run by the plugin's
  author. Nothing shows what would have happened without the plugin.
- **Slow for small changes.** A 135-line test file took 27 minutes from prompt to commit; four of them
  went on running both agents again after a three-line comment change. Token cost was not measured.
- **PASS does not mean nothing is left to decide.** Two review reports said PASS while carrying
  `owner-decision` findings. The hook reads only PASS or FAIL, so it would have let the `fmtTime` commit
  through at 06:28. The commit waited because the controller followed its instructions.
- **CI ran only afterwards.** During the run the branch was unpushed, so every verdict rests on local
  checks. It was pushed later as [pull request 1](https://github.com/yfbyek/arena-exchange/pull/1), where
  all four CI jobs passed: Go with end-to-end tests, web, Docker images and browser tests.
- **"Read-only" agents still touched the machine.** Per the ledger, review and fact-check agents created
  and dropped temporary MySQL databases, ran 16 CPU busy loops for about three minutes, and left 5 zombie
  processes in a running container.
- **The trail is local.** The gate log lives in `.git/`, the ledgers are git-ignored, and the two
  superseded trees are unreachable objects. A clone shows only the three commits and their tree hashes.

## 中文摘要

这是 taskgate 第一次真实使用的记录：2026-12-23 在 `arena-exchange`（Go + TypeScript 的交易所演示项目）上连续跑了三个任务，
89 分钟，派了 32 次 subagent，得到三个提交（`3b1045c`、`d7ad3ff`、`fc97406`）。文中每句话都出自提交历史、闸门日志、任务台账或会话记录，
没有编造的数字。

- **抓到了什么：** 没有抓到行为上的 bug。verify 五次全部通过，review 五次结论都是 PASS。实际抓到的是三处「说的和实际不一致」：
  一条测试注释被 reviewer 用实验证伪（改了 3 行）；`?limit=` 空值的处理和所有者定的规则字面上有出入（问了所有者，决定不改）；
  `/healthz` 的两条注释说得过头（fact-check 核了 45 条断言后指出，改了 8 行）。另有四个早就存在的问题，记为后续事项。
- **闸门拦了什么：** 什么都没拦。日志里三次判断都是放行。真正起作用的是「结论按暂存树的哈希存」：两次改注释之后，旧树上的两对 PASS 都不再算数，
  控制器重跑了 review 和 verify 才提交，所以 hook 没有机会拒绝。hook 的拒绝行为目前只由插件自己的测试覆盖。
- **局限：** 样本只有三个任务，没有对照；小改动很慢（135 行的测试文件从下指令到提交用了 27 分钟）；review 给 PASS 时仍可能带着要所有者决定的事项，
  而 hook 只看 PASS 或 FAIL；试跑时分支没有推送，结论全靠本地检查，事后推送并开了 PR #1，CI 四个任务全部通过；「只读」的 agent 仍然动了本机
  （建过临时数据库、跑过 CPU 压力循环、在容器里留下 5 个僵尸进程）；闸门日志和台账都只在本地，从克隆出来的仓库只能核对三个提交和它们的树哈希。
