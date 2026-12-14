# 同一盏台灯，两条执行路径

[问源](../../README.md) / [文档中心](../README.md) / 系统架构　·　[八个工程问题](../engineering/decisions.md)

“最低佣金是多少？”可以用一段费率原文回答。“这盏灯能赚多少？”还需要商品、售价、汇率、履约规则和计算过程。问源用同一套会话界面承载这两类请求，但不把所有问题都交给业务工具。

![问答走检索与修订核验，业务技能按阶段取数、计算和校验](../assets/diagrams/system.svg)

图中实线表示主要处理顺序，虚线表示技能可以复用知识检索。两列是典型路径，不是每次运行都经过的固定节点。[前端路由](../../frontend/src/router/index.ts)负责页面入口，[问答执行器](../../backend/app/modules/qa/executor.py)组织运行上下文，[技能运行图](../../backend/app/modules/skill_runtime/graph.py)编排显式技能的处理阶段。

## 知识入库：确认、写入与可见性

```mermaid
flowchart TD
    file[文档原件] --> parse[后台解析与分块]
    parse --> draft[审阅草稿并确认修订]
    draft --> write[写入向量与关键词索引]
    write --> check{读取和检索核验成功吗}
    check -- 是 --> active[复核任务有效性并切换当前索引]
    check -- 否 --> retry[保留原有指针并记录失败]
    retry -. 显式重试 .-> write
```

原件、草稿与可检索修订分别管理。后台任务写入新记录后，还要验证字段、向量和两条检索路径。单个分块核验成功后才更新活动指针；分块是否启用独立判断。新文档如果没有旧版本可用，失败不会凭空产生可用索引。这是**分块级**保证，不是整库同时替换。

[索引任务](../../backend/app/modules/indexing/runner.py) · [存储核验](../../backend/app/integrations/milvus.py) · [可检索条件](../../backend/app/modules/indexing/service.py)

## 问答：从候选片段到历史引用

```mermaid
flowchart TD
    scope[本轮知识库范围与查询] --> dense[向量相似度]
    scope --> sparse[BM25 关键词]
    dense --> fuse[按名次融合]
    sparse --> fuse
    fuse --> qualify[回查关系库中的有效修订与正文]
    qualify --> budget[按上下文预算选取证据]
    budget --> freeze[复核并固定引用快照]
    freeze --> answer[回答与原文入口]
```

以 DemoMart 为例，`0.30 USD` 是最低佣金，`15%` 是常规比例。两者必须保留在同一适用站点语境里。点击引用时，需要知道当时采用的正文、来源和修订，不能只展示文档今天的内容。检索得到片段不意味着已经检查完整文档。

[检索与冻结](../../backend/app/modules/qa/retrieval.py) · [引用识别](../../backend/app/modules/qa/citations.py) · [原文展示示例](../assets/screenshots/citation.png)

## 任务路由：咨询、选择与执行

```mermaid
flowchart TD
    question[用户提出问题] --> intent{是否要执行业务任务}
    intent -- 仅咨询 --> qa[普通问答或解释能力]
    intent -- 有执行需求 --> chosen{已明确选择技能吗}
    chosen -- 否 --> offer[可推荐有权限且可执行的技能]
    offer -. 用户选择 .-> check[检查授权与依赖]
    chosen -- 是 --> check
    check -- 满足 --> run[按技能约定执行]
    check -- 不满足 --> gap[说明缺少的能力]
```

这是显式技能和推荐入口的用户决策图，不是普通问答所有分流分支的穷举。推荐本身不等于执行。后台基于用户和技能依赖筛选候选，执行时还须检查参数和可用工具。参见[推荐规范](../specs/skill-suggestion.md)、[候选目录](../../backend/app/modules/qa/planning_context.py)与[普通问答任务分流设计](../specs/cross-border-qa-task-routing.md)。

## 利润任务：哪些步骤由程序负责

```mermaid
sequenceDiagram
    participant User as 用户
    participant Task as 技能运行器
    participant Data as 只读 ERP 与知识库
    participant Calc as 计算器
    User->>Task: 指定台灯与美国站
    Task-->>User: 请求补充售价与币种
    User->>Task: 19.99 USD
    Task->>Data: 查询采购、物流、汇率与适用规则
    Data-->>Task: 记录、引用和单位
    alt 有足够的输入与依据
        Task->>Calc: 已核对的结构化参数
        Calc-->>Task: 金额、毛利率与提示
        Task-->>User: 组织报告并核对金额和来源
    else 证据不全
        Task-->>User: 请求补充或列出已核实部分与缺口
    end
```

这张图抽象了业务交互，不代表网络请求次数。运行图按 `load_skill → collect_inputs → act → compose → verify` 组织工作。可用工具受阶段和技能包限制。任务等待补充资料时要保存状态；恢复依赖任务与交互记录，不只依赖聊天历史。更换业务场景时，费率、报价、审批建议必须各自遵守对应规则。

[利润案例](../showcases/profit-analysis.md) · [技能加载](../../backend/app/modules/skill_runtime/loader.py) · [工具来源绑定](../../backend/app/modules/skill_runtime/source_bindings.py) · [结果检查](../../backend/app/modules/skill_runtime/verify.py)

## 运行环境

| 组件 | 在上述路径中的职责 | 核查入口 |
| --- | --- | --- |
| Vue 3、TypeScript、TDesign | 页面状态、输入范围、证据抽屉与任务交互 | [前端](../../frontend/README.md) |
| FastAPI、PostgreSQL | 受权限约束的接口、运行记录、修订与业务状态 | [后端](../../backend/README.md) |
| Celery、Redis、MinIO | 异步处理与文档原件存放 | [运行与存储说明](../docker-environment.md) |
| Milvus、嵌入服务 | 关键词及向量查询 | [存储适配](../../backend/app/integrations/milvus.py) |
| LangGraph、MCP（模型上下文协议） | 按技能阶段编排，按需连接外部只读工具 | [演示 ERP](../../examples/demo-erp-mcp/README.md) · [演示中台](../../examples/demo-hub-mcp/README.md) |

继续阅读：[一次运行出现工具超时，为什么仍可能有回复？](../engineering/decisions.md) · [验证范围](../validation/repository-showcase/README.md)
