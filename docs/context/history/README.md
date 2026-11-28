# history：历史记录索引

这里是**可追溯的过程记录**的入口，不是版本日志。

- 版本级变更的权威记录在 [`CHANGELOG.md`](../../../CHANGELOG.md)，不要在 history 里重抄。
- 已确认的决策在 [`DECISIONS.md`](../DECISIONS.md)，风险在 [`RISKS.md`](../RISKS.md)。
- 只有当一段排查/迁移过程**无法压缩成一条决策或风险**、且以后可能被追问时才归档到这里。

## 归档约定

- 一个事件一个文件，命名 `YYYY-MM-简短主题.md`。
- 只写：现象、证据（命令输出、报错原文）、判断依据、结论。
- 不写完整的对话流水和操作日志；不复制代码全文，用相对链接指到源文件。
- 结论若已沉淀成决策或风险，在开头一行指向对应条目。

## 索引

暂无归档文件。以下事件已在别处以更短形式记录，不再单独归档：

| 事件 | 记录位置 |
|---|---|
| 「记住密码」报未配置 `CREDENTIAL_KEY`（base64 被 `delims==` 截断） | [`DECISIONS.md` D4](../DECISIONS.md)、[`RUNBOOK.md`](../RUNBOOK.md) 已知陷阱 |
| 普通用户登录后导航栏全空（登录响应缺 `modules`） | [`DECISIONS.md` D2](../DECISIONS.md)、[`RISKS.md` R6](../RISKS.md) |
| `create_all` 不给已有表加列 | [`DECISIONS.md` D3](../DECISIONS.md)、[`RISKS.md` R5](../RISKS.md) |
| Windows `uvicorn --reload` 残留 worker 占端口 | [`RISKS.md` R4](../RISKS.md)、[`RUNBOOK.md`](../RUNBOOK.md) 故障排查 |
