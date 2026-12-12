# 第三方声明

问源（Wenyuan）是从既有开发成果整理的新产品仓库，其中包含基于 Tencent WeKnora 参考、移植或改写的实现；新品牌和新的 Git 起点不改变代码来源。

## Tencent WeKnora

Copyright (C) 2026 Tencent. All rights reserved.

[上游 LICENSE](licenses/weknora/LICENSE) 原样保留所用 WeKnora 发行版的版权、MIT 许可文本及附带依赖声明。完整上游依赖清单不代表问源包含其中每个组件；实际依赖以 `backend/pyproject.toml`、`frontend/package-lock.json` 和 Compose 为准。

## BGE-M3 分词器

`backend/assets/tokenizers/bge-m3.json` 来自 BAAI/bge-m3 的固定修订，原始字节与摘要保持不变。许可见同目录 `LICENSE.FlagEmbedding`，来源和边界见同目录 README。

## DeepSeek V4.1 分词器与编码规则

`backend/assets/tokenizers/deepseek-v41/tokenizer.json` 来自 DeepSeek 官方
`deepseek-recipe` 固定提交 `935817c66f5d6e64838f419692545f06787e485f`，保留原始字节。
普通文本诊断编码适配了该提交的 V4.1 模板与显式特殊 token 编码规则。
来源、摘要和范围见资产目录 README；MIT 原文分别保留为 `LICENSE.tokenizer`
（Copyright 2023 DeepSeek）和 `LICENSE.recipe`（Copyright 2026 DeepSeek）。
离线诊断不等于云端准确计数；未将官方 recipe wheel 加入项目运行依赖。

## 其他组件

Skill 与检索 MCP 使用官方 Python MCP SDK `mcp==2.3.0`（MIT）和
`jsonschema==4.26.0`（MIT）。上游许可原文分别保留于
`licenses/skill-runtime/LICENSE.mcp` 与 `licenses/skill-runtime/LICENSE.jsonschema`。

## Office 解析测试样本

`test-data/chat-upload35/{P0-O,F3,F5}` 是 Office 解析测试夹具，以原始字节保留，
摘要见各目录的 `fixture-manifest.json` 或 `provenance.json`。除下列第三方字节外均为合成样本。

- `P0-O/negative/upstream-encrypted.{doc,docm,ppt,xls}` 取自 nolze/msoffcrypto-tool
  的 `tests/inputs`（MIT，Copyright (c) 2015 nolze）。来源 URL、blob 与摘要见
  `P0-O/evidence/upstream/encryption-index.json`，许可原文为同目录 `msoffcrypto-license.txt`。
- 全部 `.xlsm` 样本以及 `F3/samples/opaque-vba.{docm,pptm}` 内嵌的 `vbaProject.bin`
  （SHA-256 `0ced1464…`）取自 jmcnamara/XlsxWriter 的
  `examples/vbaProject.bin`（BSD-2-Clause，Copyright (c) 2013-2026 John McNamara）。
  来源记录见 `P0-O/evidence/upstream/retry-index.json`，许可原文为同目录
  `xlsxwriter-license-api.txt`。测试从不执行其中的宏。
- `F5` 下的 MinerU 解析结果是对合成文档调用 MinerU 云端服务得到的输出，未包含 MinerU 程序本身。


Python、前端包、容器镜像及测试夹具依照各自许可证和来源声明分发。保留第三方名称、作者、许可证、模型标识和真实服务协议，不把第三方组件重新标为问源自有服务。
