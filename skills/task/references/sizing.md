# Sizing a task

Size decides how much process a task gets. Too little and a risky change goes through on one quick look;
too much and a typo fix costs an afternoon. Size the task first, say why, and change the size when the
task changes.

## The three sizes

| | small | medium | large |
| --- | --- | --- | --- |
| Concern | one | one deliverable | several deliverables |
| Code lines changed (tests and docs not counted) | about 200 or fewer | up to about 1,000 | more, or unknown |
| Public interface, schema, configuration, dependency | untouched | may change | may change in several places |
| Modules or repositories | one | one or two | several |
| Release or migration steps of its own | none | none | yes |
| Time | under an hour | hours | more than a day |

When the rows disagree, the task is the largest size any row gives it. The line thresholds come from
`sizing.small_max_lines` and `sizing.medium_max_lines` in `.taskgate/config.json` when they are set.

## What each size requires

| | small | medium | large |
| --- | --- | --- | --- |
| implement, review, verify | yes | yes | yes, per lane |
| Task ledger (tracking) | no | yes | yes, after every change of state |
| fact-check | only when comments or docs change in bulk | same | same, per lane |
| docs | no | when documented behaviour changes | yes |
| Written plan approved by the user | no | a short brief in the conversation | yes, before any lane starts |
| Split into lanes | no | no | yes |
| Review of the whole change at the end | no | no | yes |

Every size passes the commit gate. A small task is small in ceremony, not in checking: its staged tree
still needs a review PASS and a verify PASS.

## Lanes (large tasks)

A lane is a part of a large task that can be implemented, reviewed and committed without waiting for the
others. For each lane write down its goal, the files it owns, and what it needs from other lanes. Two
lanes must not own the same file. Size each lane on its own, then run it as a small or medium task.
Lanes that do not depend on each other can run at the same time; say which ones you plan to run together
before you start them.

## Re-sizing

- It grew (another module, a schema change, far more lines than expected): tell the user in the same
  turn, move up a size, and add what the new size requires before continuing.
- It shrank (scope was cut): move down, and say which planned steps no longer apply.

Record the change of size in the ledger when there is one.

## Examples

| Task | Size | Why |
| --- | --- | --- |
| Fix an off-by-one in a pagination helper, with a test | small | one function, a few lines, no interface change |
| Rename an internal function across one package | small | mechanical, one concern, the interface outside the package is unchanged |
| Add a `--json` flag to an existing command | medium | new behaviour and a public interface change, though few lines |
| Add rate limiting to two endpoints, with configuration | medium | new behaviour, new configuration, one deliverable |
| Replace the storage layer and migrate existing data | large | several modules, a migration, more than a day |
| Add a feature that needs an API change, a client change and a release note | large | several deliverables that land in an order |

## 中文说明

档位决定流程多少。三档看六个方面：关注点、代码行数（不算测试和文档）、有没有动公共接口或配置、涉及几个模块、
有没有自己的发布或迁移步骤、要多久；几项落在不同档时取最大的。小档只走 implement、review、verify；中档加台账，
按需加 fact-check 和 docs；大档先写计划请用户确认，拆成互不抢文件的几条线，每条线单独定档、单独提交，最后整体再审一次。
三档都要过提交闸门。任务变大或变小时当轮告诉用户并改档。
