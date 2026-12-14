# 工作台图集

[问源](../../README.md) / [文档中心](../README.md) / 产品导览　·　[业务案例](../showcases/profit-analysis.md) · [系统架构](../architecture/overview.md)

![问源对话、知识库、个人记忆、能力中心和账号管理全景](../assets/screenshots/overview.png)

这些画面来自公开版本 `af9d39b` 的实际前端组件。浏览器测试用合成数据代替接口响应，示例账号、数量、调用时间和告警均不代表真实用户或线上运行情况。截图经过裁切，账号标识已遮盖。可点击单图放大。

## 先确定本轮要做什么

![新对话可选资料与业务技能，推荐题包括利润、比价和翻单](../assets/screenshots/chat.png)

直接输入问题，或从输入区选文件、知识库和技能。在同一个新对话页，可以问“美国站最低佣金是多少”，也可以明确选择新品利润核算。在前一个问题中看原文，在后一个任务中还要核对成本记录与计算来源。

[推荐题组件](../../frontend/src/components/chat/ChatStarters.vue) · [资料菜单设计](../specs/chat-composer-plus-menu.md) · [手机界面](../assets/screenshots/mobile-chat.png)

## 知识库：查到资料之后，还要能审阅

![知识库工作台的统计、列表与搜索](../assets/screenshots/knowledge.png)

列表适合按名称和状态查找，卡片适合浏览简介。进入文档后，可以检查分块、来源与确认状态。下面是文档审阅组件的虚构设备维护样本，与台灯案例没有数据关联。

![分块列表与选中分块的正文预览](../assets/screenshots/review.png)

[卡片视图](../assets/screenshots/cards.png) · [列表切换动图](../assets/animations/cards.gif) · [手机界面](../assets/screenshots/mobile-knowledge.png) · [文档详情实现](../../frontend/src/pages/knowledge-base/DocumentDetailPage.vue)

## 个人记忆：了解一条偏好从哪里来

![个人记忆概览、主题与冲突入口](../assets/screenshots/memory.png)

示例中，“先给结论，再展开原因”是个人回答偏好。点「历史与来源」检查修订，再决定是否继续启用。记忆主题和待处理冲突有独立入口。个人偏好不能替代采购规则或业务凭据。

[历史抽屉](../assets/screenshots/history.png) · [打开过程](../assets/animations/history.gif) · [手机界面](../assets/screenshots/mobile-memory.png) · [记忆页实现](../../frontend/src/pages/memory/MemoryPage.vue)

## 能力中心：技能能否执行，运行后如何排查

![能力页的只读工具与技能列表](../assets/screenshots/skills.png)

「能力」查看登记状态和授权，「链路追踪」定位单次运行中的模型与工具调用，「用量额度」查看周期累计与告警。上图为两项技能的界面样例，工具区域没有接入演示服务，不能用这张图证明工具在线。聊天推荐图使用另一组含三项技能的示例响应。

![用量额度示例中的工作空间与账户预警](../assets/screenshots/quota.png)

[调用明细示例](../assets/screenshots/calls.png) · [手机界面](../assets/screenshots/mobile-skills.png) · [能力中心实现](../../frontend/src/pages/capabilities/CapabilitiesPage.vue) · [接入只读工具](../../examples/demo-erp-mcp/README.md)

## 账号管理：管理员和普通成员看到什么

![管理员的账号创建、启停和重置入口，账号已遮盖](../assets/screenshots/accounts.png)

管理员可以管理账号和业务能力。普通成员保留对话、知识库与个人记忆入口，不显示账号管理和能力中心。下面是普通成员的知识库视图，注意侧栏差异。前端入口控制与后端授权分开验证，截图本身不证明权限隔离。

![普通成员视图没有账号和能力管理入口](../assets/screenshots/member.png)

[账号页](../../frontend/src/pages/account/AccountsPage.vue) · [路由检查](../../frontend/src/router/index.ts) · [权限接口测试](../../backend/tests/api/test_capabilities.py) · [手机界面](../assets/screenshots/mobile-accounts.png)

## 小屏阅读

![375 像素视口下的新对话、个人记忆和能力中心](../assets/screenshots/mobile.png)

使用 375 × 812 浏览器视口采集，不等同于实体手机多机型验证。[素材与检查范围](../validation/repository-showcase/README.md)
