# P0 题集与旧链基线

入口为 `cases.v1.json`。CB-01～CB-60、UX-01～UX-14、EX-01～EX-08 各保留原始文档路径、行号与 SHA-256。catalog 的 actual/verdict 始终为 null；实际执行记录独立保存。

`corpus.json` 固定 12 份自行编写的合成资料，不代表真实公司资料、现行平台政策或真实业务分布。TXT 原始字节经现有上传、原生解析、审核与索引流程进入隔离环境；历史通过先前 HTTP 提问和真实模型生成建立。没有直接伪造附件 pending 或已完成状态。

在项目 `backend` 目录运行，使用已有解释器与根 `.env` 配置。任意有效输出目录名均可，示例中的占位符需替换：

```powershell
.venv/Scripts/python.exe -m pytest tests/qa_routing -q
.venv/Scripts/python.exe tests/qa_routing/run_baseline.py --postgres --output ../docs/validation/qa-routing/runs/<新的运行目录>
.venv/Scripts/python.exe tests/qa_routing/evidence.py ../docs/validation/qa-routing/runs/<运行目录>
```

`--cases CB-01 CB-02` 可选择已建立驱动的案例；省略则运行全部 ready。输出目录必须不存在，避免覆盖证据。无 `--postgres` 时用临时 SQLite。PostgreSQL 只允许本机地址，创建独立 `qa_p0_*` schema；Milvus 用独立 `qa_p0_*` 集合。退出时删除本次 schema/集合并检查；不读写业务表、原集合、MinIO 桶或 Redis。模型仍使用已配置供应商，运行会产生实际模型调用。

HTTP 通过 FastAPI TestClient 在进程内执行，原 executor 手动领取租约；Redis、Celery 分发及常驻 API/Worker 不参与。对象存储是保留真实字节的内存适配器；附件取件依赖仅在测试进程映射到该适配器。不能将此结果称为 Docker/TCP/MinIO/浏览器部署验收。

每次运行保存：输入脚本和题集/资料快照、代码和配置指纹、实际 HTTP 请求与响应体、SSE、召回路线与 RRF、ReRank 输入/输出顺序、冻结资料及实际 prompt、回答、错误和时延。密钥不写日志；配置地址只保存哈希。现有适配器不暴露重排分数、计费 token 和费用，均写 unavailable。模型配置名是供应商别名，无法固定不可见的供应商权重版本。

`catalog.py` 只判断可观察硬条件；无执行不产生判分。即便引用编号正确，也只得到 needs_review。`assessment.json` 由当前 Agent 逐项阅读回答和采用证据后记录行为判定，不是用户业务验收或独立复审；旧链不暴露任务计划/条件出处时，完整案例仍为 not_assessable，有明确违规时为 fail。

`evidence.py` 校验输入快照、原始 GET/SSE 和冻结输入一致性，其通过不能替代回答语义正确性。尚无驱动的场景保留逐条 blocked 原因；EX-04～EX-08 保留 deferred。当前没有针对新 QA、Skills、MCP、个人记忆或计算器的交付声明。

历史精确复现：主基线的 inputs 包含当时脚本、题集与资料快照；当前 catalog 的 source 哈希会随文档状态同步而更新。重跑旧快照需检出 manifest.base_commit 的业务源码/文档，并使用该次 inputs 中的运行脚本；供应商别名版本和采样未固定，重复答案不保证逐字一致。
