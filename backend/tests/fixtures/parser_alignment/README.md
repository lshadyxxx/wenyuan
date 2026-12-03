# 固定解析夹具

保存用于离线回归的合成 ZIP、Markdown、结构数据、期望值和来源锁定信息。输入按原始字节保留，摘要不会因产品改名更新。

项目根执行 `backend/.venv/Scripts/python.exe -m pytest backend/tests/unit/test_parsed_output.py backend/tests/unit/test_result_processing.py -q`。

固定产物不是问源的新上传记录，不证明供应商实时解析或业务资料的效果。外部 Go 源码对照工具未迁移，来源锁定文件保留历史输入来历。
