# HANDOFF · TF-DCA 接入形态改道：做成可插拔插件（2026-12-23 19:2x）

## 用户决定（改道，优先级高于上一份 handoff 的「遗留 1. 线上接线」）

TF-DCA **不往 pi 里做手脚，也不改 wb-workbench 代码**，做成**可插拔插件**挂在 pi 上。
四条硬要求：**解耦**（独立进程/独立存储，不隶属 pi 运行时）；**可拔插**（删掉一行配置即回到旧行为）；**鲁棒**（插件挂了 pi 照常跑，fail-open，不抛错不阻塞）；**轻**（不加重 pi 的内核/不新增内置工具，保持它的极简工具哲学）。

## 已核实事实（Hermes 侧，省你一轮）

- pi 有扩展机制：`~/.pi/agent/extensions/*.ts|js`（`pi.registerTool` / `pi.on("input")` / `before_agent_start` / `pi.registerMcpServer` / `pi.registerCommand`），可 `-e ./x.ts` 临时加载；也可在 `settings.json` 的 `extensions` 里列路径。
  文档：`<NPM_GLOBAL>\@earendil-works\pi-coding-agent\docs\extensions.md`
- pi 也支持 `mcp.json`（stdio：command/args/env/cwd；HTTP：url/headers；另有 exposure/toolExposure/timeout）。
- wb-workbench 每轮临时 agent-dir 会拷 settings.json / mcp.json；`tool_router.patch_mcp_config` 把它里面每个 server 的 toolExposure 强制成 `{"*":"deferred"}`（除原 exact hidden 与 basics/选中的 direct）→ **新增 server 的工具默认 deferred，需 tool_search 加载**。
- 以上两条需**你实测确认**（临时 agent-dir 是否能让 ~/.pi/agent/extensions 生效），别照抄我的话。

## 交付

1. **方案二选一并写理由**（给对比表：侵入度 / 拔插成本 / 故障面 / 要不要改 wb-workbench）：
   - A（推荐）= **MCP server**：Python 独立进程（与 TF-DCA 同栈），mcp.json 一行注册；拔插=改配置；fail-open 天然
   - B = TypeScript 扩展：只能做薄适配层（转发到 TF-DCA HTTP），≤150 行，禁内嵌业务逻辑
2. 原型落在 `<TF_DCA>\pi-plugin\`：代码 + `INSTALL.md`（写清「Hermes 侧一步做什么」，因为沙箱写不了 ~/.pi/agent）
3. 工具面 **≤2 个**：`tf_context(task)` 返回 bundle（分区 + T/S/U/X + 来源/日期），可选 `tf_truth_check(claim)`；JSON schema + 版本号
4. **鲁棒性测试（给数字）**：服务不可用 / 超时(≥3s) / 空结果 / 畸形 JSON / 断线重连 → pi 照常跑不阻塞不终止；**拔插对照**：装上生效、拔掉 5 个样例行为与现在完全一致；召回原文一律当数据（引号/JSON），不进指令位
5. **接上「候选绑断言」**：事实区只出 T/S，冲突区出 X 两边都报，U 只进参考区——用你已有的 gate/assertions 产物做输入，给 3 个真实任务样例的 bundle 输出各一份
6. **不改 wb-workbench 代码**。若确实必须改（如 patch_mcp_config 白名单、settings 拷贝），只写「提案 + diff 草稿 + 风险评估」进 `PI-PLUGIN-PROPOSAL.md`，不要进生产
7. 回一份 **≤30 行应答表**：选定方案 / 文件 / 测试数字 / 待 Hermes 安装步骤
