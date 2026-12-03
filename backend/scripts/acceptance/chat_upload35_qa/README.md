# 附件问答验收工具

保留离线证据检查器、合成输入和相应回归测试，作为问源后续验收的基础。迁移没有复制旧执行证据，也没有把历史运行结果计为问源通过。

根目录执行离线测试：

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) 'backend'
backend/.venv/Scripts/python.exe -m pytest backend/tests/unit/chat_upload35/ac_live backend/tests/unit/chat_upload35/ac_lifecycle_live -q
```

`questions.json`、`modes.json` 等是合成题目与检查合同，不能替代实际 HTTP、模型调用、来源散列、运行身份和语义核验。

`run.py` 的真实采集需要显式 origin、runtime、observations 和全新输出目录；使用前必须针对问源当前版本重新固定身份、命名空间、预算与授权范围。不得沿用其他实例的账号、进程或数据。

`lifecycle_live.py` 和 `mode_live.py` 保留原有离线安全测试，但历史在线采集入口已禁用，避免暂停或联系旧环境。后续须单独适配问源运行身份及恢复机制后才能启用。导入和离线测试不访问 Docker、数据库或模型。
