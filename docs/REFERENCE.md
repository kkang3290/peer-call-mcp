# 与参考包 v6 的关系

参考输入：`gemini-codex-workflow-kit-20261206-v6.zip`。
只解压到新的隔离目录进行静态阅读；没有运行包内安装器、脚本或修改其配置。

## 保留的核心

- 派单前精确核对工作目录，不猜同名项目。
- 自包含任务单：目标、上下文、权限范围、验收标准。
- plan/review 只读，edit 明确可写范围。
- 同任务/同提供者会话返工，区分发出消息与得到结果。
- 回执后必须读 diff、验证证据与真实检查；两轮审查拒绝后停止自动循环。
- 桌面桥接不可用不静默降级后台；发送不确定不盲目重发。
- 缺授权时只停止依赖该授权的步骤，不擅自发布。

## 本实现的改变

| 参考包 | PeerCall MCP |
|---|---|
| Gemini/Antigravity 主控 → Codex | 任一 CLI 可作当前主控，只调用其他客户端；结果回主控，不自动循环转派 |
| 规则/Skill 加两种 Codex Bridge | 共享任务数据库、MCP 工具、可选执行适配器 |
| 提示词约束为主 | 增加原子租约、状态机、幂等、路径预约、结构化回执、派单者验收 |
| 安装器复制全局规则并注册配置 | 只生成非覆盖配置片段，用户决定如何合并 |
| 默认桌面可见 | 默认不自动启动模型；用户要求调用且 CLI 已启用时显式派发并等待，人工 peer 或桌面 Bridge 仅明确选择时使用 |
| 包中指定具体模型/档位 | 不固定或虚构模型可用性，沿用本机真实提供者默认值 |
| 截图可直接内联返回 | 本版仅文本回执/证据引用，避免随模型路径读取任意本机文件 |

## 桌面适配不是重写 GUI 控制器

本包通过 MCP 客户端调用参考 Bridge 的已有契约：

- resolver：`codex_resolve_project(directory)` → matched/projectName。
- desktop：`codex_threads()` → 可见线程 project/cwd/threadId。
- 投递：`codex_new(project,message)` 或 `codex_send(threadId,message)`。
- 回收：`codex_result(threadId,waitSeconds)` → status/messages。

新建/发送与回收保持同一 desktop Bridge 进程，保留其“本轮发送时间”的内存上下文。

这里不把参考包的 CDP 内部实现复制进发行包，也不替用户自动开放调试端口。真实桌面兼容性仍受安装版本、项目可见性、调试服务与用户授权影响。
