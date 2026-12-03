# BGE-M3 分词器

文件 `bge-m3.json` 来自 BAAI 发布的 `BAAI/bge-m3`，固定修订 `31e47391fcbda65be526abe98e646b3c6cd845a8`。原地址：
https://huggingface.co/BAAI/bge-m3/resolve/31e47391fcbda65be526abe98e646b3c6cd845a8/tokenizer.json

当前环境通过该文件的 hf-mirror 镜像取得；SHA-256：`21106b6d7dab2952c1d496fb21d5dc9db75c28ed361a05f5020bbba27810dd08`。启动不联网下载，运行时验证摘要，禁止截断和补齐；保留模型特殊 token。仅有 tokenizers 资产，不包含模型权重。模型上限 8192、维度 1024 的发布依据为 FlagOpen/FlagEmbedding 的 research/BGE_M3/README.md；模型卡声明 MIT 许可。

历史研发记录（2026-10-25，未在问源实例重验）：当时 SiliconFlow 部署的观察为：中文及 emoji 计数与 usage 一致；8191、8192 token 返回 1024 维向量，8193、8194 返回 400。该历史记录仅适用于当时的模型部署，不可视作任意同名服务的保证。最终输入为子块保存正文，无隐藏前缀或自动拆分。更换模型时须替换分词器、摘要与上限并重新确认；不得只修改模型名称。

模型卡原始许可声明保留在该固定修订的 README（`license: mit`）；同一官方 FlagOpen/FlagEmbedding 项目的 MIT 原文见本目录 `LICENSE.FlagEmbedding`（从上游 LICENSE 原样取得，保留上游归属）。该文件不是新项目自创的授权声明。

`.gitattributes` 对此 JSON 禁用 Git 换行转换，确保 Windows 检出后仍保持上述 SHA-256。
