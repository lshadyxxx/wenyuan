# P0-S 合成来源清单样本

本目录只验证真实文件的字节、页/成员结构、已有 locator 与来源清单映射。没有运行 OCR、Office 转换、上传、索引或模型服务；不得据此登记新格式为真实服务验收通过。

- `two-pages.tiff`：真实两页 RGB TIFF，分别渲染 `TIFF PAGE ONE 00123` 和 `TIFF PAGE TWO 2514.00`；两个 PNG 与对应 TIFF 页的像素完全相同。
- `two-chapters.epub`：ZIP 容器、未压缩首项 mimetype、container.xml、OPF spine、导航与两章 XHTML。
- `two-members.mhtml`：真实 multipart/related，两个有安全相对 Content-Location 的 base64 HTML MIME part；member hash 指解码后的字节。
- `two-members.xmind`：JSON 结构 ZIP 样本，content.json 保存 root/child 关系；metadata.json 与 manifest.json 独立存在。只证明该 JSON 内部结构，没有用 XMind 应用验证，也不承诺所有 XMind 版本。

各 `.source-manifest.json` 可用 `load_source_manifest()` 严格读取；原件、清单、成员和逐页 PNG/pixel hash 在 `expected.json` 中固定。archive member 的 filename 是原容器中的逻辑相对路径，不是请求 URL 或宿主文件路径；MHTML 的绝对 Content-Location/Content-ID 需由 F4 安全映射成稳定逻辑成员名。

重建命令（在仓库根目录 PowerShell）：

```powershell
$env:PYTHONPATH = (Join-Path (Get-Location) 'backend')
$env:PYTHONDONTWRITEBYTECODE = '1'
& 'backend/.venv/Scripts/python.exe' test-data/chat-upload35/P0-S/generate_samples.py
```

生成器使用已有 Pillow 13.0.0 与 Python 3.14.0 标准库，ZIP 时间与 MIME boundary 固定；本环境中重建字节已逐文件相等核验。升级 Pillow 后应先检查渲染差异，再决定是否更新样本；不要通过无条件覆盖 expected 来掩盖产品回归。
