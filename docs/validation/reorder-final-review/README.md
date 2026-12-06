# 翻单终审评估验证记录

2026-12-06，分支 `feat/reorder-final-review`。变更基线为 `cd4009c`，设计稿和执行计划位于提交 `390d84e`。

## 环境与命令

在仓库根目录创建 Python 3.14.0 虚拟环境并安装仓库已有的测试依赖。

```powershell
python -m venv backend/.venv
backend/.venv/Scripts/pip install -e "backend[test]"
```

以下命令在 `backend/` 下运行，`PYTHONPATH=.`。

| 任务 | 提交 | 命令 | 通过 / 跳过 |
| --- | --- | --- | --- |
| 1 演示中台 | `c0dcb23` | `./.venv/Scripts/python.exe -m pytest tests/skill_runtime/test_demo_hub_mcp.py -q` | 2 / 0 |
| 2 计算器 | `64bb27a` | `./.venv/Scripts/python.exe -m pytest tests/skill_runtime/test_reorder_review_calc.py tests/skill_runtime/test_foundation.py -q` | 30 / 0 |
| 3 Skill 包 | `12bf20e` | `./.venv/Scripts/python.exe -m pytest tests/skill_runtime/test_foundation.py tests/skill_runtime/test_stage_contracts.py -q` | 21 / 0 |
| 4 来源与核对 | `743004e` | `./.venv/Scripts/python.exe -m pytest tests/skill_runtime/test_reorder_review_bindings.py tests/skill_runtime/test_source_bindings.py tests/skill_runtime/test_answer_integrity.py tests/skill_runtime/test_calculation_inputs.py -q` | 45 / 0 |
| 5 受控端到端 | `8fc77ba` | `./.venv/Scripts/python.exe -m pytest tests/skill_runtime/test_reorder_review_flow.py -q` | 6 / 0 |

任务 3 另外执行了包加载检查。

```powershell
./.venv/Scripts/python.exe -c "import sys; sys.path.insert(0,'.'); from app.modules.skill_runtime.loader import load_package; p=load_package('../skills/reorder-final-review'); print(p['name'], sorted(p['references']))"
```

```text
reorder-final-review ['assets/report-template.md', 'references/clarification.md', 'references/glossary.md', 'references/recovery.md', 'references/sop.md', 'schemas/result.schema.json']
```

任务 5 通过问答和任务交互 API 验证了通过、驳回、缺报价、选单续接、改量重算及连接失败。模型为脚本化模型，MCP 调用使用演示服务函数，知识库通过确认与索引流程写入 SOP 全文。

## 部署配置与全量回归

任务 6 的验证基于 `8fc77ba` 及本次提交中的部署配置和能力目录断言。仓库根目录执行了以下检查，两条命令均无标准输出，退出码均为 0。

```powershell
docker compose --profile demo config --quiet
git diff --exit-code cd4009c -- contracts/openapi.json frontend
```

在 `backend/` 下执行全量回归。

```powershell
$env:PYTHONPATH='.'
./.venv/Scripts/python.exe -m pytest tests/skill_runtime tests/api/test_capabilities.py -q
```

```text
209 passed, 23 skipped, 1 warning in 469.15s (0:07:49)
```

计划记录的基线为 171 通过、23 跳过。本次新增 38 项通过，跳过数为 23。警告来自 FastAPI 调用已弃用的 OpenTelemetry 日志模块。

## 待验收

实际 Docker 构建、容器运行和真实模型对话由验收人验证，包括 SOFA-M3 选单后完整结果、STOOL-F2 驳回和 DESK-L1 缺报价的部分结果。
