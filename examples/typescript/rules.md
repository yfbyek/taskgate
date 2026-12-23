# Project rules: TypeScript (example)

Copy this file to `.taskgate/rules.md` and edit it. The implement agent follows these rules and the review
agent checks the change against them, so write only rules you want enforced. Delete what does not apply to
your project and add your framework's conventions at the end.

把这份文件复制到 `.taskgate/rules.md` 再改。implement 照这些规则写，review 照这些规则审，所以只写你真的要执行的规则。
不适用的删掉，框架自己的约定加在最后。

## Types / 类型

- `strict` stays on in `tsconfig.json`. Do not loosen compiler options to make an error go away.
  `tsconfig.json` 里保持 `strict`。不为了消掉报错去放宽编译选项。
- No `any`. Use `unknown` and narrow it. A cast with `as` needs a comment saying why it is safe.
  不用 `any`，用 `unknown` 再收窄。用 `as` 断言时要有注释说明为什么安全。
- No non-null assertion (`!`) on values that come from outside the function.
  对函数外面来的值不用非空断言（`!`）。
- A `switch` over a union ends with a `never` check, so a new member is a compile error.
  对联合类型做 `switch` 时结尾加 `never` 检查，这样新增成员会编译报错。

## Data from outside / 外部数据

- Validate data at the boundary (HTTP responses, form input, environment variables, storage) with a schema,
  and derive the type from the schema instead of writing it twice.
  外部数据（HTTP 响应、表单输入、环境变量、存储）在边界处用 schema 校验，类型从 schema 推出来，不写两遍。
- Identifiers and money cross the API as strings. Do not do arithmetic on money with `number`.
  ID 和金额在接口上用字符串传。不用 `number` 对金额做运算。

## Async / 异步

- Every promise is awaited, returned, or explicitly handled. No floating promises.
  每个 promise 都要 await、返回，或者明确处理。不留悬空的 promise。
- Errors are caught where something can be done about them. An empty `catch` needs a comment.
  在能处理的地方捕获错误。空的 `catch` 要有注释。

## Modules / 模块

- Named exports. No default exports, except where the framework requires one.
  用具名导出。除非框架要求，不用默认导出。
- No new dependency without asking.
  加依赖前先问。

## Tests / 测试

- A test for a fix must fail without the fix.
  修复对应的测试，在没有修复时必须失败。
- Tests assert on behaviour the user can observe, not on calls to mocks.
  测试断言用户看得到的行为，不断言对 mock 的调用。
- Tests do not depend on each other, on the wall clock, or on the network.
  测试之间互不依赖，也不依赖系统时钟和网络。

## Your framework / 你的框架

Add the conventions of your UI framework, router, data fetching and styling here.
在这里写你的 UI 框架、路由、数据获取和样式的约定。
