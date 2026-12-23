# Example configurations

Each folder holds the two files taskgate reads from a project. Copy the pair that is closest to your
project into `.taskgate/` at the repository root, then edit them.

```
mkdir -p .taskgate
cp <taskgate>/examples/go/config.json .taskgate/config.json
cp <taskgate>/examples/go/rules.md    .taskgate/rules.md
echo ".taskgate/tasks/" >> .gitignore
```

## config.json

JSON has no comments, so the fields are described here.

| Field | Meaning |
| --- | --- |
| `language` | A label for people. Nothing reads it. |
| `checks` | The commands that must pass before a commit, in order. The verify agent runs each `run` command from the repository root and treats exit code 0 as a pass. `name` is how the check is called in reports. An empty list means there is nothing to run; leaving the key out makes verify fail with "no checks configured". |
| `sizing.small_max_lines` | Changed code lines up to which a task can be small. Default 200. |
| `sizing.medium_max_lines` | Changed code lines up to which a task can be medium. Default 1000. |
| `gate.enabled` | `true` or `false`. `false` switches the commit gate off for this repository. A value that is neither, or a config file that is not valid JSON, blocks every commit until it is fixed. |

Checks should be commands that work offline and leave no new files behind. If a check writes files
(coverage reports, build output), add those paths to `.gitignore`; otherwise verify fails because the
working tree no longer matches what is staged.

## rules.md

Plain language rules for your language and framework. The implement agent follows them and the review
agent checks the change against them. Keep the list short enough that every rule is one you would send a
change back for.

---

# 示例配置

每个目录里是 taskgate 从项目里读的两份文件。把最接近你项目的那一对复制到仓库根目录的 `.taskgate/` 下再改，
命令见上面。

## config.json

JSON 不能写注释，字段在这里说明。

| 字段 | 含义 |
| --- | --- |
| `language` | 给人看的标签，没有程序读它。 |
| `checks` | 提交前必须通过的命令，按顺序。verify 在仓库根目录逐条跑 `run`，退出码 0 算通过；`name` 是报告里的叫法。空列表表示没有要跑的；不写这个键，verify 会以「no checks configured」判不通过。 |
| `sizing.small_max_lines` | 改动的代码行数不超过它，任务可以算小档。默认 200。 |
| `sizing.medium_max_lines` | 改动的代码行数不超过它，任务可以算中档。默认 1000。 |
| `gate.enabled` | `true` 或 `false`。`false` 表示这个仓库关掉提交闸门。不是这两个值，或者配置文件不是合法 JSON，所有提交都会被拦，直到改好。 |

检查命令应该能离线运行，并且不留下新文件。如果某个检查会写文件（覆盖率报告、构建产物），把这些路径加进
`.gitignore`；不然工作区和暂存区不一致，verify 会判不通过。

## rules.md

用平常的话写你的语言和框架规则。implement 照着写，review 照着审。列表保持短，每一条都应该是你会因为它把改动打回去的规则。
