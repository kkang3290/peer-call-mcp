# 主动协作策略

PeerCall 提供调用能力；主控模型决定何时使用。`--policy` 将**操作者授权、模型行为规则和服务端限制**分开，不需要用户每次点名另一个 CLI，也不把 MCP 变成常驻调度器。

## 三种模式

| mode | 主控应如何行动 |
|---|---|
| `manual` | 用户明确要求委派时才执行；未传 `--policy` 时保持原行为 |
| `suggest` | 发现有价值的独立工作时先建议具体子任务，获得确认后执行 |
| `auto` | 操作者预先授权后，满足触发条件就主动委派，先简短说明目的；本版仅 plan/review + cli |

模式是主控行为规则，不是服务端对真实用户确认的证明。服务端看不到完整用户回合，不能确认模型是否真的获得了某次同意。**auto 不跳过宿主工具审批，也不覆盖更高优先级的禁止委派规则。**

### auto 触发条件

非简单研发任务开始时，主控调用 `hub_status` 读取当前策略。在任务可独立验收且收益超过交接成本时：

- 独立调查值得并行，主控能够同时推进其他工作。
- 非平凡改动后，需要针对具体正确性风险做独立只读审查。
- 两条不同排查路径仍未定位问题，需要独立调查视角。

简单问答、机械性变更、局部小改、强串行工作自行处理。不强行凑齐所有模型，不按品牌假设工具能力。不给独立调查者附带主控的预设结论。

每条用户请求建议最多新建两个子任务，**这是行为约束，不是可验证的每请求硬预算**。服务端另外执行下面的持久限额。

## 配置与启用

1. 将 `examples/policy.example.json` 复制到**目标项目外、由自己控制的私有目录中的新文件**。不要直接把仓库中的公共示例路径当可信策略。
2. 保持文件为当前用户所有的普通文件；不允许直接 symlink、group/other 访问或大于 64 KiB。对复制后的文件设置：

   ```bash
   chmod 600 /绝对路径/私有配置/collaboration.json
   ```

3. 示例默认 `manual`。确认愿意消耗对应提供者额度后，显式把 `mode` 改为 `auto`；需要先观察建议时改为 `suggest`。
4. 与已启用的 adapter 配置一起重新生成片段：

   ```bash
   python3 -I /绝对路径/peer-call-mcp/peer_call_mcp.py \
     --project /绝对路径/你的项目 \
     --adapters /绝对路径/私有配置/adapters.json \
     --policy /绝对路径/私有配置/collaboration.json \
     config --output /绝对路径/全新输出目录
   ```

5. 人工合并三端 MCP 连接片段，并安装下面的项目规则；不会自动改动已有配置。
6. 重启/重新加载对应 MCP。策略在主控启动时冻结；修改文件不会影响已经运行的主控，重启后才生效。worker 执行主控已准入的任务，不重新读取策略文件；适配器仍保留原有加载语义。

共享 state 的所有主控连接应统一携带 `--policy`。模型不能通过工具参数添加或更改策略。

### 策略字段

`version` 必须是整数 `1`。其他字段可省略，传入策略文件时默认如下：

| 字段 | 默认 | 校验/含义 |
|---|---|---|
| `mode` | `manual` | manual / suggest / auto |
| `allowed_targets` | 当前端以外的全部 peers | CLIENTS 中的无重复列表；自身会被排除，允许空列表禁用全部出站目标 |
| `allowed_modes` | `["plan", "review"]` | plan / review / edit 的无重复列表 |
| `allowed_transports` | `["cli"]` | cli / codex_desktop 的无重复列表，仅约束出站 dispatch |
| `max_open_tasks` | `2` | 整数 1..1000；未收口任务上限 |
| `max_dispatches_per_window` | `6` | 整数 1..100000；窗口内准入次数上限 |
| `window_seconds` | `3600` | 整数 1..604800；滚动窗口秒数 |

拒绝未知字段、错误类型、重复枚举值、无效版本和 `auto + edit/desktop`。布尔值不能冒充整数。空白名单意味着不允许该类操作，不是“无限制”。策略无效时启动失败，不静默回退。

**未传 `--policy`**：保持 manual、原有显式 edit/desktop 能力，不新增硬限额。即使没有策略，仍照常记录 claim 历史。

**传了策略**：白名单与额度适用于这个服务的全部出站委派，包括用户明确要求的调用。模型声明“这是人工调用”不获得豁免。显式编辑需操作者切换到允许 edit 的 manual/suggest 策略，并另外启用适配器的 `allow_edit`。

策略约束出站 requester，不干扰接收别的主控派来的人工 peer 任务。`task_claim` 本身不启动提供者进程；它仍按 assignee/lease 校验。队列中新建任务暂存的 `transport=peer` 也不意味着已经调用模型。

## 安装主控规则

配置生成器另外输出：

- `peercall-rules.md`：可复制的项目指令，包含行为模式、触发条件和执行闭环。
- `INSTALL-COLLABORATION.md`：手动合并与核验步骤。

`initialize.instructions`、`hub_status.collaboration_policy.guidance` 和 MCP `collaborate` prompt 使用同一规则渲染入口。**暴露 prompt 或连接 MCP 不等于宿主已经加载了规则**。

- Claude Code：人工将短规则合入目标项目实际加载的 `CLAUDE.md`。
- Codex：人工将短规则合入目标项目实际加载的 `AGENTS.md`。
- Antigravity/agy：本包尚未验证原生项目规则入口，先核对本机文档，不凭名称猜文件路径。可在会话开始显式提供规则，但不能宣称已永久安装。

已有文件只合并相关段落，不覆盖原内容；是否创建新文件由操作者决定。不自动改全局提示词或权限配置。安装时的模式文案只是快照，规则要求以运行时 `hub_status` 为准。

分别核验：**连接成功 → 规则已加载 → 主控实际主动调用**。`doctor` 只能检查前者和本地配置，不能证明后两者。真实模型试验需操作者另行授权额度。

## 状态与执行闭环

旧 `configured_peers/transports` 继续表示适配器可用性，不承诺已登录/有额度。

新增 `hub_status.collaboration_policy`：

- 有效 mode、白名单与限额；`configured` 表示提供了策略文件。
- `eligible_peers`：目标白名单与可用 CLI 的交集；不是认证成功的证明。
- `open_tasks` / `open_tasks_remaining`、`dispatches_used` / `dispatches_remaining`。
- `retry_after_seconds`：窗口额度至少需等待多久；不触发自动重试。
- `worker_context`、`autonomous_ready` 与 `blockers`。
- `instruction_loading` 始终明确为未验证；服务端无法感知客户端是否真的加载了项目规则。

`autonomous_ready` 表示可开始**新的**只读 CLI 协作。已排队任务不需要再占一个新建名额，仍由 dispatch 独立检查；状态展示是快照，不代替事务准入。

```text
hub_status → task_create → task_dispatch(cli)
           → task_result → 主控核验证据 → task_decide(expected_attempt=已核验轮次)
```

没有目标或额度不足时，不循环建单、不切通道、不把 queued 宣称为已开工。非必要协作可以自行完成并说明限制；用户明确要求外部复核而无法完成时，要报告未完成项。

## 持久限额的精确定义

范围是**同一 state 数据库 + requester 客户端标签**，不是单个聊天或真实用户请求。同一客户端的多个窗口共享计数，其他客户端分别计数。

### 未收口任务

除 `accepted/cancelled` 外全部占位：queued、running、submitted、rejected、failed、interrupted。

- 新建任务占一位，幂等返回原单不再占位。
- accepted → followup 重新占位；rejected → followup 已占位，不重复计算。
- 失败/中断需核对旧进程后取消，不自动清理。submitted 需真实核验后接受，不能为腾名额草率通过。
- 启用策略时已有任务超额：停止新增/启动，仍可读取、验收或安全取消。

它不是 OS 进程并发上限。取消不是回滚，也不证明旧 worker 已经停止。

### 调用预留

复用 `claimed` 审计事件，按事件的 transport 统计 cli/codex_desktop，JOIN task 的 requester 归属，不按接单方 actor 归属，也不看任务当前 transport/status。

计数检查与 `_claim()` 在同一个 `BEGIN IMMEDIATE` 事务内；并发连接不能同时抢到最后一个名额。每次同会话 followup 后重新 dispatch 都计一次。

- 配置、权限、状态、额度预检拒绝不计次数、不启动进程。
- claim 事务提交即消耗一次预留；其后启动失败、崩溃、超时、取消均不退款。
- 到期事件离开滚动窗口后释放额度；不是等待中的后台自动重试。
- 旧版/无策略的 CLI/desktop claim 历史也会纳入当前窗口。

额度衡量**准入的启动尝试**，不是成功模型调用数、token 数或美元。SQLite 与进程启动不能成为一个原子操作，因此保守保留发送不确定的预留。

### 部署边界

每个加载策略的服务对自身所有出站调用强制检查，共享库中的记录共同计量。但是**未加载策略或旧版本的实例本身仍可能超额启动**；之后受限实例会看见其历史并拒绝新调用。这不是整个 OS 用户不可绕过的总预算。

不同 state、直接启动 CLI、同用户篡改数据库/环境/配置不在该限制内。没有宿主可信 user-turn/审批事件，不能把模型自报 request ID 变成真正的每请求预算或人工确认凭据。

## 错误与恢复

| 代码 | 处理 |
|---|---|
| `INVALID_POLICY` | 修正版本、字段、权限和项目外路径，再重启；不降级 |
| `POLICY_DENIED` | 报告超出白名单；仅操作者能变更策略，不自行扩大权限 |
| `OPEN_TASK_LIMIT` | 核验并收口已有任务，不盲目取消、不换新任务循环 |
| `DISPATCH_LIMIT` | 报告等待时间；不自动重试、退款或切换身份/状态库 |
| `DEPTH_LIMIT` | 自动 worker 不能 create/dispatch/followup 继续出站派单 |

本版不保证模型每次都触发，不提供闲置 IDE 唤醒、递归协作、自动编辑或自动发布。需要“固定必经外审”时，应另做宿主可信事件和完成门禁，不能只增加更强措辞的提示。
