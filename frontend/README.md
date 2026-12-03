# 问源前端

Vue 3、TDesign、Pinia、Vue Router 与 Vite，默认入口为真实工作台，`/prototype/knowledge?variant=A` 为演示原型。原型使用内存数据，外部解析与模型效果均为模拟。

```powershell
npm ci
npm run dev
npm run build
```

默认开发地址为 `http://127.0.0.1:5175/`，API 代理目标为 `http://127.0.0.1:8001`。根 `.env` 可修改端口，模型密钥不会暴露给前端。

真实页面包括登录、首次改密、知识库、文档审核、处理任务、聊天与引用、服务状态和管理员账号管理。生产能力通过后端接口获取，原型解析候选仅用于演示。

`npm run build` 检查契约哈希、TypeScript 并生成生产包。修改后端 Schema 后，在项目根运行 `backend/.venv/Scripts/python.exe backend/scripts/export_contract.py` 更新契约与类型。
