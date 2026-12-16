# 验证记录

## 2026-12-16 · 0.5.0

macOS、Python 3.15.0、SQLite 3.54.1 环境下，`make test` 的 **93 项测试全部通过**。在临时目录安装官方 `@modelcontextprotocol/sdk@1.32.2` 后运行 `scripts/verify-sdk.mjs`，三个 stdio 客户端互操作通过，包括拒绝错误的验收轮次，随后用已核验的轮次接受回执。

相对 0.4.0 新增 17 项测试，覆盖取消与实际投递的先后顺序、主进程退出后仍有子进程持有管道、续聊标识缺失或变化、过期验收决定、人工父任务轮次、大小写别名、SQLite 并发启动和非 BMP 路径的 TOML 解析。

另在临时项目中执行以下复测。

- 并发认领和策略名额测试各重复 40 次，均通过。三端并发初始化全新和已有状态库各 150 次，另在持续查询任务期间打开 360 次连接，均完成。
- 受控 CLI 的主进程退出后，子进程保留输出管道并忽略 SIGTERM。配置 1 秒超时，约 1.35 秒记录失败，确认同组子进程未完成预定的延迟写入。
- CLI 和桌面 Bridge 夹具均成功接收含 100,000 个汉字的任务并返回回执。

本轮仅使用受控提供者和 Bridge 进程，未调用真实模型、未连接真实桌面，也未修改已安装的客户端配置。未验证 Windows、Linux 和其他 Python 版本。

## 2026-12-09 · 0.4.0 主动协作策略回归，76 项通过

```bash
make test
```

本次先运行原有 47 项测试确认基线，再补测试观察缺失策略/CLI 参数的预期失败，分阶段实现后运行完整套件：**76 tests 全部通过**（原有 47 项 + 新增 29 项），`ResourceWarning` 仍视为错误。

新增验证覆盖：

- 无策略保持 manual、原有 edit/desktop 能力；三种行为模式受同一出站硬限制。
- 严格策略版本/类型/字段/大小、项目外路径、普通私有文件校验，非法配置不初始化状态。
- 任务名额的并发准入、幂等不重复占位、failed/submitted 保留名额、accepted/rejected followup 的不同计数。
- 线程/独立 CLI 进程竞争最后一个 dispatch 名额，只有一次 claim 成功；SQLite 事务中的真实事件计数，不是内存模拟额度。
- 旧/无策略 claim 历史、requester 与事件 actor 区分、peer claim 不计次数、历史 transport 变化、窗口到期、跟进、启动失败和取消不退款。
- 主控策略快照、worker 不重新读取策略、接单方出站策略不误拦入站工作、worker 不能 followup 激活旧委派。
- manual 可配置更宽白名单但不绕过 adapter 编辑权限；受控桌面调用与 CLI 共享预留额度；auto 拒绝 edit/desktop。
- 三端生成配置实际启动本地 CLI 并保留策略，MCP status/resource/工具拒绝一致，生成规则与安装说明为 0600 且不覆盖已有文件，doctor 不调用提供者。

这些测试只使用临时项目、真实 SQLite/stdio 和 `tests/fake_provider.py` 受控进程；只在明确验证“claim 后进程启动失败”的一项中 mock 进程创建边界。**未调用真实模型，未修改已安装客户端配置，未消耗提供者额度。**

本次没有重新执行历史官方 SDK 互操作或原型真实模型联调。`manual/suggest/auto` 在真实主控模型中的触发效果、项目规则原生加载，尤其 agy 项目规则入口，仍需经操作者另行授权后逐端验证。协议和计数通过不等于模型必然主动协作。

## 历史：2026-12-07 PeerCall 回归测试，47 项通过

```bash
make test
```

在本仓库执行，**47 tests 全部通过**；将 `ResourceWarning` 视为错误。环境：macOS / Darwin 25.6.0，Python 3.15.0，SQLite 3.54.1。

本次改名先验证预期失败，再实现新的公开标识：

- MCP server name：`peer-call-mcp`。
- MCP 配置键：`peercall`。
- 资源 URI：`peercall://project`、`peercall://inbox`。
- 默认状态目录：`~/.local/state/peer-call-mcp/<project-hash>/`。
- 自动 worker 环境标记：`PEERCALL_WORKER=1`，仍禁止下游创建与派发。
- 委派策略：一个主控按需调用其他 peers，模型结果返回主控。

回归覆盖共享 SQLite 持久化、原子认领、租约 fencing、幂等去重、编辑范围冲突与 symlink 规范化、状态权限、结构化回执、失败检查验收门禁、同任务返工、两次审查拒绝熔断、有界等待、非覆盖配置生成、MCP stdio 协议与异常恢复。

适配器测试实际启动受控子进程，覆盖权限参数、失败输出、超时、取消、输出上限、会话续聊；包括 Antigravity 原生 NDJSON 与 Codex 非 Git 项目参数。可选桌面 Bridge 以受控 MCP 进程验证项目匹配、同连接回收和发送不确定不重试。

**常规测试不调用模型，也不消耗提供者额度。** 当前仅内置 Claude Code、Codex、Antigravity 三种 CLI；不据此宣称已支持任意 CLI 插件。

## 官方 MCP SDK 互操作

使用项目外独立安装的 `@modelcontextprotocol/sdk@1.32.2`，Node.js 24.14.1：

```bash
node scripts/verify-sdk.mjs /absolute/sdk/package/directory /absolute/python3
```

通过实际 stdio 进程验证：

1. 三种控制身份共享同一个临时项目状态库。
2. 工具枚举包含 `task_result`；目标枚举排除当前主控。
3. 创建、认领、回执与验收；非认领者看不到 lease token。
4. Prompt、`peercall://project` 资源与错误状态可用。

成功输出：

```text
PASS: official MCP SDK → 3 stdio clients → shared SQLite → claim/receipt/accept, prompts/resources, errors
```

SDK 仅为可选测试依赖，安装禁用 scripts、固定版本，不随仓库捆绑；本次对其独立安装的 lockfile 重新执行 `npm audit --omit=dev`，结果 **0 vulnerabilities**。服务本身没有第三方运行依赖。

## 重命名前原型：真实模型联调

下面是本项目原型在同日完成的真实联调。公开重命名之后未为重复连接测试再次调用真实模型。

### 真实 Claude Code 主控 → Codex + Antigravity

启动真实 Claude Code CLI 模型会话，加载临时 MCP 配置，仅批准所需协作工具，不提供主控文件或 shell 内置工具。模型实际执行 9 次工具调用：

```text
hub_status
  → task_create(codex)
  → task_create(antigravity)
  → task_dispatch(codex, cli)
  → task_dispatch(antigravity, cli)
  → task_result(codex)
  → task_result(antigravity)
  → task_decide(codex, accept)
  → task_decide(antigravity, accept)
```

两个真实 CLI 均返回预期固定文本回执，任务最终均为 `accepted`；主控退出码 0，总计约 **38.7 秒**。结束后另行读取 SQLite 核对 requester、target、summary 与 accepted 状态，而非只相信模型陈述。

### 真实 Claude 协作者与非 Git Codex

以实际 MCP 测试客户端驱动真实 Claude CLI 协作者，以及非 Git 临时项目中的真实 Codex CLI，均返回预期回执并验收，合计 **10.37 秒**。

这里的 MCP 控制身份不是控制模型，不能把“客户端指定 codex 身份”写成“真实 Codex 主控模型已经跑通”。

### Antigravity 原生协议与续聊

确认 `agy` 原生输入为：

```json
{"event":"user","message":{"role":"user","content":"任务正文"}}
```

使用 `--input-format stream-json --output-format stream-json --print ""`；`-p -` 不代表普通 stdin 输入。

通过真实 MCP dispatch → 回执 → 验收 → followup → dispatch 完成两轮，复用同一个 `conversation_id`，最终 accepted，约 **19.28 秒**。使用 `--sandbox` 与 `--mode plan`，没有绕过权限。

这些任务仅要求固定文本结构化回执，不读取业务源码、不修改文件。它们证明连通性、回执、验收和会话延续，不证明实际研发任务质量。

## 尚未验证的范围

- Codex / Antigravity 真实模型作为主控，自主选择 MCP 工具调用其他协作者。
- 真实 Claude / Codex 原提供者会话续聊；受控夹具已覆盖，真实 Antigravity 续聊已测。
- 用户日常交互会话的安装、热加载与人工验收。
- 真实仓库编辑、长任务、自动 diff 核验、浏览器与截图能力。
- Codex 桌面 App / CDP / 外部参考 Bridge 的真实端到端流程。
- Windows/Linux 真机与 Python 3.11–3.14 多版本矩阵。

路径预约不是 OS 隔离；模型回执不是修改事实的证明。仓库示例适配器默认禁用，编辑权限默认关闭；不会自动安装客户端配置或提交、推送、发布业务代码。
