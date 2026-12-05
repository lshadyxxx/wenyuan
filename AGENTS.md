# 项目协作规范

`wenyuan`（问源）是知识库问答产品。业务设计以 `docs/mvp-design-baseline.md` 为基线；报告区分设计、演示原型、自动化测试、真实验证和部署状态。

工程初始化和本地提交已授权；业务实施按用户明确范围推进。仅按用户明确要求执行代码评审，跨智能体复审由用户主动切换。

## 按需阅读

- 讨论领域对象或业务边界时读取 `CONTEXT.md` 与相关 `docs/adr/`。
- 修改部署或配置时读取 `docs/docker-environment.md`，根 `.env` 是唯一配置入口，密钥不入库。
- 处理问题分流时读取 `docs/agents/issue-tracker.md` 和 `docs/agents/triage-labels.md`。
- 修改依赖、资产或分发方式时保留 `LICENSE`、`THIRD_PARTY_NOTICES.md` 与对应第三方许可。

测试证据须对应本仓库实际版本；原始夹具和来源摘要按字节保留。
