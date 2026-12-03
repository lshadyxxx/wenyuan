# 问源后端

稳定 ASGI 入口为 `app.main:app`。本地服务通过[根目录 Compose 配置](../docs/docker-environment.md)启动。

## 开发检查

安装 Python 3.13 或 3.14，并从仓库根目录执行下列 PowerShell 命令。

```powershell
py -3.13 -m venv backend/.venv
backend/.venv/Scripts/python.exe -m pip install -e './backend[test]'
$env:PYTHONPATH = Join-Path (Get-Location) backend
backend/.venv/Scripts/python.exe backend/scripts/export_contract.py --check
backend/.venv/Scripts/python.exe -m pytest backend/tests/api/test_openapi_contract.py backend/tests/api/test_knowledge_bases.py backend/tests/api/test_accounts.py backend/tests/api/test_lightweight_uploads.py backend/tests/unit/test_memory_policy.py -q
```

这些回归覆盖公开候选的接口契约、账户、知识库、轻量上传和记忆策略。历史验收回放、未核实再分发条件的 Office 样本及真实供应商记录需由维护者使用自己的数据单独复验。
