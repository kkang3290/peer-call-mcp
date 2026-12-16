# PeerCall MCP

**Delegate across coding CLIs. Keep control.**

通过 MCP，让当前 coding CLI 按需调用其他 CLI 协作者，统一派单、回收、续聊与验收。

当前版本：**0.5.0** · Python **3.11+** · **零第三方运行依赖**

**一个 CLI 主控，调用所需的 CLI 协作者，结果返回主控。**

首版内置 Claude Code、Codex、Antigravity CLI 适配器；项目名称与协作模型不限定客户端数量。新增客户端仍需实现适配与测试，当前不支持仅填一个任意 CLI 名称就自动接入。

| 当前主控 | 可以调用 |
|---|---|
| Claude Code | Codex、Antigravity |
| Codex | Claude Code、Antigravity |
| Antigravity | Claude Code、Codex |

不是三者自动循环转派：不调用自身，自动协作者不能继续新建或派发任务。

首次真实模型联调在重命名前的原型上完成：一个 Claude Code 模型会话自己调用 MCP，分别派发到真实 Codex 和 Antigravity、等待回执、验收并汇总；另已验证 Claude CLI 作为协作者返回结果。本仓库改名后重新验证了测试与协议互操作，未把历史实测冒充本次重新调用。详见 [验证记录](docs/VERIFICATION.md)。
Codex/Antigravity 作为主控的目标列表与服务器身份已验证；未把它们的主控模型流程冒充已实测。

参考 `gemini-codex-workflow-kit-20261206-v6` 的项目核对、派单、同会话返工、回执和门禁思路，重新实现为各端对等的 MCP 中枢。不是把两端规则简单加上一个名字，也不是自动修改客户端的全局提示词。

## 能做什么

- 已支持的客户端连接同一项目的共享 SQLite 任务库，任一端都可以派单、接单。
- `plan` / `review` / `edit` 模式；编辑任务必须声明相对路径范围。
- 原子认领、租约心跳、过期隔离；重启 MCP 后任务与审计记录仍在。
- 编辑范围冲突检查；支持不同目录并行，避免两个任务同时预约同一子树。
- 结构化回执：改了什么、真实执行了什么检查、结果与未解决风险。
- **提交回执不等于验收**：只有派单方核实后才能接受；存在失败检查时不能接受。
- 同任务追加上下文、同提供者会话返工；只读审查被拒绝两次后熔断。
- 显式启用的 Claude / Codex / Antigravity（`agy`）CLI 异步执行，支持查询、超时、取消和原会话追问。
- 可选 `manual / suggest / auto` 协作策略：一次显式授权后按条件主动只读委派；服务端持久限制未收口任务与窗口调用预留次数，配置生成器同时交付项目规则和安装说明。
- 可选接入参考包已有的 **Codex 桌面可见 Bridge**；项目不匹配、回执不确定时停止，不静默换通道。

## 必须理解的边界

> **MCP 是工具协议，不是 IDE 唤醒器。**

| 通道 | Claude Code | Codex | Antigravity | 是否自动执行 |
|---|---|---|---|---|
| `peer` 收件箱（人工协作可选） | 支持 | 支持 | 支持 | 否：目标会话主动检查、认领 |
| `cli`（需操作者启用） | 支持 | 支持 | 支持 `agy`，已真实验证 | 是：新启动独立后台 CLI |
| `codex_desktop`（需启用已有 Bridge） | 可派单 | 可接单 | 可派单 | 是：进入 Codex 桌面会话 |

- `peer` 不会操控窗口，不会给闲置模型推送自动执行指令。目标端需要用户说“检查协作收件箱”。
- CLI 会消耗对应提供者额度，使用本机已有登录；新进程**不是原 IDE 当前聊天窗口**。
- Antigravity CLI 的命令通常为 `agy`；可能安装在 `~/.local/bin/agy` 而没有加入当前 PATH。适配器请使用实际绝对路径；`doctor` 同时检查 PATH 和 `~/.local/bin`。
- 本版通过 `agy` 原生 NDJSON stdin 投递提示词，用 `conversation_id` / `--conversation` 续聊；不是桌面远控。
- 路径范围是**协作预约与回执检查**，不是文件系统沙箱。尤其桌面任务与手工接单仍依赖客户端权限和用户监督。
- 不内置提交、推送、合并、发布、付款或对外发送操作。
- 默认不启用 CLI、不启动或重启客户端、不覆盖已有配置。

## 环境

- Python **3.11+**，包含标准库 `sqlite3`。
- 运行服务**零第三方依赖**，不需要 pip/npm/uv、API key 或常驻 HTTP 端口。
- CLI 通道另需已安装、已登录的 `claude` / `codex` / `agy`。
- 桌面通道另需参考包的 Bridge、Node.js 和已就绪的 Codex 调试服务；本包不捆绑或执行参考 ZIP。
- 自动化测试在 macOS 上通过；未做 Windows 真机认证。Windows CLI 适配需原生可执行文件，不承诺 `.cmd` 启动器可直接使用。

## 获取源码

```bash
git clone https://github.com/kkang3290/peer-call-mcp.git
cd peer-call-mcp
python3 -I peer_call_mcp.py --help
```

不需要安装 Python 包；先按下文生成配置，再按需启用本机已登录的 CLI。

## 1. 生成客户端配置

从 0.4 升级时，请重启共享状态库的所有 MCP 连接并刷新工具定义。两种验收决定都必须把核验过的任务顶层 `attempt` 传给 `task_decide.expected_attempt`。自编调用脚本和已安装的项目规则也需要同步更新。遇到 `STALE_ATTEMPT` 时，先重新阅读和核验新回执。

macOS 现在按磁盘上的实际目录名计算默认状态路径。以前若用不同大小写启动过同一项目，请核对旧连接的 `hub_status.state`，需要保留历史时让各端显式使用原 `--state`。已有的多份数据库不会自动合并。

在保留本目录位置的前提下运行；`--project` 换成**你实际开发项目的绝对路径**，不要传项目名称。

```bash
python3 -I /绝对路径/peer-call-mcp/peer_call_mcp.py \
  --project /绝对路径/你的项目 \
  config --output /绝对路径/新配置目录
```

生成：

```text
新配置目录/
├── claude.json          # mcpServers.peercall
├── codex.toml           # [mcp_servers.peercall]
├── antigravity.json     # mcpServers.peercall
├── peercall-rules.md    # 可合入项目指令的协作规则
└── INSTALL-COLLABORATION.md # 手动安装/核验说明
```

三份配置中项目和状态路径相同，`--client` 分别为 `claude`、`codex`、`antigravity`。
状态默认保存在 `~/.local/state/peer-call-mcp/<规范化项目路径哈希>/`，避免写入业务源码或被 Git 意外收录。
也可在 `config` 之前显式指定 `--state /绝对路径/私有状态目录`；各端必须一致。

生成器只输出配置片段，**不会安装、合并或覆盖你的现有配置**。输出目录已有同名文件时拒绝覆盖；重新生成请换新目录。

### Claude Code

把 `claude.json` 中的 `mcpServers.peercall` 条目合入目标项目 `.mcp.json`。没有 `.mcp.json` 时可使用整份生成内容。不要替换已有其他 MCP 条目。

新会话加载配置后用 `/mcp` 检查 `peercall`。

### Codex

把 `codex.toml` 的 `[mcp_servers.peercall]` 表追加/合并到 `~/.codex/config.toml`；若已有同名表，先比对，不要重复声明。

### Antigravity CLI（agy）

先用 `agy mcp add --help` 核对本机语法，再按生成片段中的 command/args 注册。例如：

```bash
/绝对路径/agy mcp add peercall -- /绝对路径/python3 -I /绝对路径/peer-call-mcp/peer_call_mcp.py \
  --project /绝对路径/你的项目 --client antigravity \
  --adapters /绝对路径/私有配置/adapters.json serve
```

`--` 用于把后面的 Python 参数原样交给服务器。自定义了 `--state` 时也要带上同一路径。没有启用 CLI 适配器则省略 `--adapters` 两个参数；peer 收件箱仍可使用。

这是操作者执行的注册命令，本包不会自动修改 `agy` 的已有 MCP 配置。`antigravity.json` 是同一 stdio 入口的 JSON 配置片段，供支持原始配置导入的客户端使用。

### 核对

在各端分别让模型调用：

```text
请调用 peercall 的 hub_status，确认 project 是当前项目，controller 是当前 CLI，peers 恰好是其他客户端，configured_peers 显示它们的 CLI 已启用。
```

如果还没有 MCP 连接，可用本地诊断入口：

```bash
python3 -I /绝对路径/peer-call-mcp/peer_call_mcp.py \
  --project /绝对路径/你的项目 --client claude doctor
```

`doctor` 只查本机配置与可执行文件，不发送模型请求，也不证明提供者认证已经可用。

## 2. 一个主控调用其他协作者

先按下一节启用对应 CLI，并在当前主控加载带 `--adapters` 的配置。然后在 Claude Code 中说：

```text
请通过 peercall 调用 Codex，只读检查认证接口的边界条件；
再调用 Antigravity，只读检查登录页错误态与交互一致性。
使用已启用的 CLI 通道，等两个回执回来后由你核验、汇总。
不允许下游继续派单，不修改文件，不提交或发布。
```

主控按此顺序执行：

```text
hub_status
  ├─ task_create(target=codex)       → task_dispatch(cli) ──┐
  └─ task_create(target=antigravity) → task_dispatch(cli) ──┤
                                                         ↓
                               task_result(wait_seconds=30)
                                                         ↓
                               主控核验 → task_decide → 汇总
```

只需要一个协作者时只调用一个，不强制凑齐三模型。不把另一个已打开的 CLI 窗口当作可被注入的会话；执行的是独立的、有任务记录的新 CLI 会话，后续可用保存的会话 ID 续聊。

换 Codex 或 Antigravity 作主控时，仅使用对应 `--client` 配置，其他客户端自动成为 peers；不是另写六套桥接路由。
`tools/list` 的 target 枚举排除当前主控，服务端也拒绝给自身派单。自动 worker 的创建与 dispatch 都被拒绝。

`task_create` 本身只建单，不启动模型；`task_dispatch` 才调用。目标未启用时应报告配置缺失，不能静默降级为人工排队或声称已开工。人工 `peer` 收件箱模式仍保留，但只在用户明确要求时使用。

可选操作手册：[`skills/peercall-collaboration/SKILL.md`](skills/peercall-collaboration/SKILL.md)，服务也暴露 `collaborate` MCP prompt。

### 让主控主动协作（可选）

只连接 MCP 不等于模型会主动委派。新增策略将“适配器可用”“操作者允许主动调用”“主控何时调用”分开：

| 模式 | 行为 |
|---|---|
| `manual` | 用户明确要求才委派；不传策略时保持原有行为 |
| `suggest` | 主动建议具体子任务，确认后执行 |
| `auto` | 一次授权后，在有独立并行调查、具体风险审查或排查受阻时主动只读委派 |

将 [`examples/policy.example.json`](examples/policy.example.json) 复制到**目标项目外的私有新文件**，设置当前用户所有、权限 `0600`。示例默认 manual；同意提供者额度消耗后才显式改 auto，并与 adapter 配置一起生成新片段：

```bash
python3 -I /绝对路径/peer-call-mcp/peer_call_mcp.py \
  --project /绝对路径/你的项目 \
  --adapters /绝对路径/私有配置/adapters.json \
  --policy /绝对路径/私有配置/collaboration.json \
  config --output /绝对路径/全新输出目录
```

人工合并 MCP 片段，并按生成的 `INSTALL-COLLABORATION.md` 把短规则合入客户端实际加载的项目指令。**不会自动覆盖已有规则或配置；MCP prompt 可用不等于已加载。** agy 原生项目规则入口尚未验证，文档不猜路径。

主控重启后，`hub_status.collaboration_policy` 显示有效模式、eligible_peers、额度和阻断原因。默认策略限制 2 个未收口任务、每 3600 秒 6 次调用预留；第一版 auto 仅 plan/review + cli，不跳过宿主审批。修改策略后须重启；接单 worker 不重新读取策略。

限额按同一 state + requester 客户端标签计量，不是真实用户请求硬预算；未加载策略/旧版实例仍可能超额启动。策略下用户点名也不豁免硬限制，无策略部署保留原显式 edit/desktop 能力。完整规则、配置字段与恢复流程见 [主动协作说明](docs/AUTONOMY.md)。真实模型主动触发本次尚未联调，不把协议/受控测试当成该证明。

## 3. 启用 CLI 调用

**自动调用需要显式启用；示例适配器默认禁用，不会在加载 MCP 时自动启动模型。**

1. 复制 [`examples/adapters.example.json`](examples/adapters.example.json) 到**项目外、自己控制的私有目录**。
2. 把 `command[0]` 改为真实可执行文件的绝对路径。不要填 shell 命令，不要用 `sh -c`。
3. 只把需要的适配器设为 `"enabled": true`。默认 `allow_edit: false`。
4. 携带适配器配置重新生成各端片段：

```bash
python3 -I /绝对路径/peer-call-mcp/peer_call_mcp.py \
  --project /绝对路径/你的项目 \
  --adapters /绝对路径/私有配置/adapters.json \
  config --output /绝对路径/另一份新配置目录
```

5. 先 `task_create`，再由派单端**显式**调用：

```json
{"task_id":"任务 UUID","transport":"cli"}
```

对应工具是 `task_dispatch`，不是 `task_create`。未配置/未启用/编辑未授权时拒绝启动，原任务保持排队。
`hub_status.transports` 只表示配置有效、命令存在，不代表真实提供者已验证。

### Antigravity CLI 配置示例

```json
{
  "antigravity": {
    "enabled": true,
    "command": ["/绝对路径/agy"],
    "allow_edit": false,
    "timeout_seconds": 120
  }
}
```

对 `target="antigravity"` 的任务调用 `task_dispatch(..., transport="cli")`，就会启动真实 `agy`。提示词走 stdin，不进入进程命令行。无需 Antigravity 桌面 App 或调试端口。

### CLI 的具体权限

- Codex：`read-only` / `workspace-write` 沙箱，`approval=never` 表示遇需授权操作直接失败，**不是**禁用沙箱。忽略用户配置以减少全局 MCP 的递归启动。`--skip-git-repo-check` 仅允许显式绑定的非 Git 目录使用 CLI，不取消沙箱或授权检查。
- Claude 只读：仅提供 `Read,Glob,Grep` 文件工具，`dontAsk`；不提供 Bash、写工具或额外 MCP。
- Claude 编辑：需操作者开启 `allow_edit`，使用 `acceptEdits`，提供编辑和 Bash 工具但不授予全面绕权参数；需要额外授权的操作仍可能被拒绝。不是每个允许执行的 Bash 命令都能被路径范围限制。
- Antigravity：始终 `--sandbox`；plan/review 使用 `--mode plan`，edit 需额外 `allow_edit` 并使用 `--mode accept-edits`。遵循原生权限模式，不声称 plan 模式构成逐文件 OS 隔离。
- 不使用任何 `dangerously-...` 绕权开关。
- `PEERCALL_WORKER=1` 阻止本中枢的自动 worker 再次自动派单；不能把提示词或这个环境标记当成对恶意代码的安全隔离。
- 不指定模型或推理档位；沿用提供者实际默认值，不把参考包中的型号当作本机已经支持的事实。

`task_get` 返回 `running`、`submitted`、`failed` 或 `interrupted`，以及可用时的 `session_id`。
`task_followup` 后再次显式 `task_dispatch`，使用原提供者会话续聊。自动执行必须返回有效会话 ID，续聊返回的 ID 必须与原会话一致。缺失或不一致时停止，保留原会话记录，人工核查后再决定下一步。

## 4. 可选：接入参考包 Codex 桌面 Bridge

在适配器配置中启用 `codex_desktop`，指向**已由你安装和信任**的参考包服务：

```json
{
  "codex_desktop": {
    "enabled": true,
    "allow_edit": false,
    "timeout_seconds": 600,
    "command": ["/绝对路径/node", "/绝对路径/codex-bridge/app-bridge/server.mjs"],
    "resolver_command": ["/绝对路径/python3", "-I", "/绝对路径/codex-bridge/scripts/server.py"]
  }
}
```

- 派单：`task_dispatch(task_id="...", transport="codex_desktop")`。
- 实际顺序：目录精确解析 → 可见线程与 cwd 核对 → `codex_new` / `codex_send` → 同一 Bridge 进程轮询 `codex_result`。
- 参考 Bridge 在内存里记录本轮发送时间，因此新建/发送/回收保持**同一 stdio 连接**，防止把上一轮结果认成本轮完成。
- 项目至少要有一个能被 Bridge 列出的可见会话，且 cwd 与目标项目精确一致；不凭同名猜项目。
- 端口未就绪、项目不匹配、发送后未返回 threadId：停止，不重启客户端、不重发、不切 CLI。
- 最终回答要求结构化回执；不能解析时记失败，不把“已发消息”宣称为“任务完成”。
- 继承参考包基于桌面内部结构/CDP 的版本脆弱性；升级后需要重新验证。
- 目前保存文本回执，不自动导入截图二进制。截图/浏览器证据可在 summary/risks 中记录项目内文件引用，由派单方人工核验。

## 工具与流程

共 **14 个工具**，详见 [`docs/TOOLS.md`](docs/TOOLS.md)。

```text
create → queued → claim/dispatch → running → submit → submitted → accept → accepted
                                           │                      └→ reject → rejected
                                           │                                   └→ followup → queued
                                           ├→ lease expiry → interrupted（不自动重派）
                                           └→ adapter failure → failed（不自动重试）
非 accepted 任务 → requester cancel → cancelled（不是回滚）
```

`failed/interrupted` 不允许直接自动续跑。先检查旧进程/桌面任务是否仍在执行，手动停止并核对改动，然后取消原任务；确需重做时用新任务、新幂等键。编辑预约保留到 accepted/cancelled，防止异常后的未知写入与新任务重叠。

独立任务可按不重叠路径并行。人工 peer 接单者可在当前租约内创建并验收一层只读子任务，未收口时父任务不能交付。父任务提交、取消、过期或进入新一轮后，旧子任务不能继续返工。CLI 和桌面任务不能作为父任务。同目录的可写子派单被拒绝，需在独立 worktree 配置另一个项目中枢。

## 测试

标准测试命令：

```bash
python3 -I -W error::ResourceWarning -m unittest discover -s /绝对路径/peer-call-mcp/tests -v
```

当前验证内容见 [`docs/VERIFICATION.md`](docs/VERIFICATION.md)。常规自动化测试使用受控适配器进程，不消耗模型额度；另已在用户授权下用真实 Claude Code 主控模型调用真实 Codex/Antigravity，并补验真实 Claude 协作者和 Codex 非 Git 项目执行。这里只验证连通性、回执和主控流程，不把它当作实际研发任务质量证明。

可选官方 SDK 互操作验证（SDK 单独安装，运行时不依赖它）：

```bash
node scripts/verify-sdk.mjs /绝对路径/node_modules/@modelcontextprotocol/sdk /绝对路径/python3
```

## 文件

```text
peer_call_mcp.py                     # 单文件 MCP + SQLite + 显式适配器 + 配置生成器
examples/adapters.example.json   # 默认全部禁用
examples/policy.example.json     # 默认 manual 的私有策略模板
examples/task.example.json       # 派单示例
skills/peercall-collaboration/      # 可选各端共用协作 Skill
rules/peercall-collaboration.md     # 可选精简规则，不自动安装
docs/                           # 工具契约、安全边界、参考包差异、验证记录
tests/                          # 自动化测试与受控提供者进程
scripts/verify-sdk.mjs           # 官方 SDK 各端 stdio 集成验证
```

安全限制、数据存储和清理说明见 [`docs/SECURITY.md`](docs/SECURITY.md)。

## 后续扩展

增加新的 CLI 时，需要补充客户端身份、命令与权限映射、最终结果解析、会话续聊和回归测试，再纳入配置生成器。共享任务状态、租约、回执与主控验收流程保持一致；不需要为每一对 CLI 单独建立桥接路由。

本版尚未实现第三方适配器插件注册，当前支持范围以上面的内置适配器为准。

## 本版不做

自动操控 Antigravity 桌面 UI、自动唤醒闲置 IDE、跨机器公网服务、模型 API 转发、GUI 控制面板、自动合并发布、自动截图上传。这些不是当前 CLI 协作闭环的前置条件；不会把未实现能力写成已支持。

## License

[MIT](LICENSE)。外部提供者 CLI 与可选参考 Bridge 不随本项目分发，其许可及使用条款由各自项目决定。
