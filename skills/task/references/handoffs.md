# Hand-offs: what each subagent is given and what it returns

A subagent starts with nothing but its own definition and your prompt. Put every input below in the
prompt, as labelled lines. Point at files by path instead of pasting them.

## Inputs

| Agent | Give it |
| --- | --- |
| `taskgate:implement` | `dir` (absolute repository root), `task` (what to do and the acceptance criteria), `scope` (files or directories it may change); in a fix round also `findings` (numbered) |
| `taskgate:review` | `dir`, `tree` (from the READY block), `task` (with acceptance criteria and scope); in a re-review also `previous` (the earlier findings) |
| `taskgate:verify` | `dir`, `tree`, `scope` |
| `taskgate:fact-check` | `dir`, `targets` (files and line ranges, or "the staged diff"), optionally `sources` |
| `taskgate:docs` | `dir`, `files` (the only files it may edit), `facts` (what changed and where), `audience` |
| `taskgate:summarize` | `files`, `question`, optionally `known` |
| `taskgate:tracking` | `dir`, `task` (short name), `date` (today), `facts` (confirmed, one line each) |

Example prompt for implement:

```
dir: /home/dev/src/shop
task: Orders with zero items must be rejected with error code EMPTY_ORDER.
  Acceptance: POST /orders with an empty items array returns 400 and EMPTY_ORDER;
  a test covers it; existing order tests still pass.
scope: internal/orders/
```

## Outputs

Each agent's last message starts with a keyword on its own line. Read the fields; do not rely on the
agent's prose around them.

| Agent | Starts with | Fields |
| --- | --- | --- |
| implement | `READY` or `NOT READY` | `dir`, `base`, `tree`, `changed`, `outside-scope`, `checks`, `not-run`, `open-questions` |
| review | `REVIEW` | `dir`, `tree`, `summary`, `findings`, `checked`, then the verdict line |
| verify | `VERIFY` | `dir`, `tree`, `working-tree`, `checks`, `scope`, `after`, then the verdict line |
| fact-check | `FACT-CHECK` | `dir`, `summary`, `claims`, `contradictions`, `outside-targets` |
| docs | `DOCS` | `dir`, `changed`, `new-claims`, `conflicts`, `open-questions` |
| summarize | `SUMMARY` | `answer`, `figures`, `decisions-needed`, `contradictions`, `not-covered` |
| tracking | `TRACKING` | `updated`, `conflicts` |

## Reading a READY block

1. Every field is present. A missing field goes back to the same agent to fill in.
2. `checks` shows commands, exit codes and real output. "All passed" with no output is not a result.
3. `tree` equals `git -C <dir> write-tree` now. If it does not, something changed after the hand-back;
   find out what before dispatching review.
4. `outside-scope` and `open-questions` are dealt with before review: decide with the user, then either
   widen the scope and send the agent back, or leave it for another task.

## Reading review and verify

- Review findings carry a grade: `blocking`, `fix-before-commit`, `owner-decision`, `not-this-change`.
  The first two make the verdict FAIL. Relay all four kinds to the user.
- The last line of each report is the verdict line:
  `TASKGATE-VERDICT: <review|verify> <PASS|FAIL> tree=<hash> dir=<path>`.
  A hook reads that line when the agent hands back and records the verdict if it holds up. You do not
  record anything.
- The verdict line must be the last line of the report, with nothing after it. A report with no verdict
  line records nothing; a report that mentions a verdict but ends some other way also cancels that
  agent's earlier PASS for the staged tree. Either way the gate stays closed: dispatch the agent again.

## 中文说明

subagent 启动时只有自己的定义和你写的提示，所以表里每一项输入都要写进提示，文件给路径不贴全文。每个 agent 最后一条
消息以固定关键词开头（READY、REVIEW、VERIFY、FACT-CHECK、DOCS、SUMMARY、TRACKING），只认字段不认周围的话。
READY 块要核四件事：字段齐全、检查有真实输出、树哈希和现在的 `git write-tree` 一致、范围外改动和未决问题先处理。
review 和 verify 的最后一行是结论行，由 hook 读取并记录，控制器自己不记。
