# 工具契约

所有工具参数均在服务端校验：未知字段、错误类型、空文本、越界数字均拒绝。
客户端身份由启动时 `--client` 固定，项目由 `--project` 固定，不能从任务参数改项目或命令。

## 14 个工具

| 工具 | 必填参数 | 用途 |
|---|---|---|
| `hub_status` | 无 | 规范化项目路径、本端身份、状态目录、通道配置可用性及限制 |
| `task_create` | target, title, instruction | 创建任务；不调用模型 |
| `task_list` | 无 | 任务摘要；可选 status/target/limit，最多 100，默认 50 |
| `task_inbox` | 无 | 交给本端的 queued/running/interrupted，以及自己派出的待处理回执/异常任务，最多 100 |
| `task_get` | task_id | 当前任务、回执、会话标识、最近 100 条审计事件；不泄漏别人的 lease_token |
| `task_result` | task_id | 返回任务；可选 wait_seconds=0..30，默认 0，仅对 running 有界等待，不启动、重试或验收 |
| `task_claim` | task_id | 仅接单端原子认领 queued；可选 lease_seconds=30..3600，默认 300 |
| `task_heartbeat` | task_id, lease_token | 仅当前有效接单租约续期；沿用认领时长 |
| `task_submit` | task_id, lease_token, summary, changed_paths, checks, risks | 提交结构化回执，状态变 submitted |
| `task_decide` | task_id, expected_attempt, decision, reason | 派单方只能接受或拒绝所核验的轮次，失败检查禁止接受 |
| `task_followup` | task_id, instruction | 派单方将 accepted/rejected 任务排到下一轮，保留任务与提供者会话 |
| `task_message` | task_id, body | 参与方追加持久上下文；不是自动发送新一轮消息 |
| `task_cancel` | task_id, reason | 派单方取消非 accepted 任务及未收口子任务；不是回滚 |
| `task_dispatch` | task_id, transport | 仅派单方显式调用已启用的 cli/codex_desktop 适配器；无自动降级 |

## 当前主控与等待结果

`hub_status` 返回 `client` / `controller`（当前启动身份）、`peers`（其他客户端）、`configured_peers`（CLI 配置有效且命令存在的 peers）和 `delegation_policy`。配置可用不代表登录、额度或模型已验证。

`tools/list` 为当前主控生成 `task_create.target` 枚举，只包含其他客户端；服务端同样拒绝自身目标。自动 worker 不能新建或派发任务，结果应返回主控。

manual 下用户明确要求、suggest 下本次获得确认，或 auto 下满足主动协作条件且策略允许时，流程为 `task_create → task_dispatch(cli) → task_result → 主控核验 → task_decide`。不能把 queued 当作已经调用，也不能失败后静默改成人工收件箱。

### 可选 collaboration_policy

操作者可通过启动参数 `--policy` 加载项目外的私有 JSON 策略。`hub_status` 新增 `collaboration_policy`，不改变既有字段含义；详细契约见 [AUTONOMY.md](AUTONOMY.md)。

- `mode` 为 manual/suggest/auto；`configured` 表示提供了策略。无策略时保持 manual 和原有显式 edit/desktop 权限，不新增硬限额。
- `allowed_targets/allowed_modes/allowed_transports` 限制所有出站委派，包括用户点名的任务；auto 仅允许 plan/review + cli。适配器 enabled/allow_edit 仍单独校验。
- `eligible_peers` 是目标白名单与已配置 CLI 的交集；旧 configured_peers/transports 仍仅表示适配器可用性，不证明真实认证可用。
- `open_tasks/open_tasks_remaining` 统计除 accepted/cancelled 外的 requester 任务；create 和 accepted 的 followup 需要新名额。
- `dispatches_used/dispatches_remaining/retry_after_seconds` 统计窗口内 claimed 事件的 cli/codex_desktop 预留，按任务 requester 而非事件 actor 计。跟进、失败和取消均不退款；peer claim 不计提供者调用。
- `autonomous_ready/blockers` 是开始新只读 CLI 委派的快照；已排队任务由 dispatch 单独检查。`worker_context` 标识自动 worker；`guidance` 提供当前行为规则，`instruction_loading` 明确未验证宿主加载情况。

计量范围为同一 state + requester 标签，不是聊天/用户回合。最终权限/额度检查与 claim 同事务完成；spawn 失败也保留预留。无策略实例不受新限额强制检查，但其 claim 历史会被受限实例计入；不同 state 不共享总预算。

策略在主控启动时冻结，不通过工具参数修改、不由 worker 再读取。`task_claim/heartbeat/submit` 仍按接单方和租约校验，不把接单方的出站策略误用到入站人工 peer 工作。

`task_result(task_id, wait_seconds=30)` 只在任务仍 running 时等待，状态改变即返回完整任务；超时仍返回 running，不重新派发、不自动验收。同步 stdio 连接可能被这次等待占用最多 30 秒，其他进程的连接独立。仅在仍 running 时继续等待，避免忙轮询。

## 创建任务

```json
{
  "target": "antigravity",
  "title": "检查登录页错误态",
  "instruction": "检查加载、空态、网络错误与重复提交。只读；给出代码位置或真实截图证据。",
  "mode": "review",
  "acceptance": ["指出具体触发路径", "列出未验证条件"],
  "scopes": [],
  "idempotency_key": "login-review-001"
}
```

- `target`: claude/codex/antigravity，不能与派单者相同。
- `mode`: plan/review/edit，默认 review。计划与审查的回执不能声明修改文件。
- `scopes`: edit 必填。使用精确相对路径，不支持 glob、仓库根目录、隐藏目录、绝对路径或越界 symlink。内部 symlink 会规范化到真实路径再检查冲突。预约和回执校验均遵循项目卷的大小写规则，尚未创建的路径也参与比较。
- `acceptance`: 验收点数组，建议填写。服务不会让另一个模型自动裁定自然语言验收点是否已满足。
- `parent_id`: 可选，仅人工 peer 流程。只有 running 父任务的接单方可创建一层只读子任务。子任务绑定创建时的 `parent_attempt`，只有该轮人工租约有效时才能认领、续期、提交或返工。旧数据缺少绑定时按第 1 轮处理。
- `idempotency_key`: 可选、最多 128 字符，同一派单者范围内唯一。相同参数重复调用返回原任务；相同键不同参数报冲突。**重试派单应使用它**，不要在发送回执不确定时换键重发。
- `title` 最多 200 字符，instruction 最多 100,000；数组最多 100 项、单项最多 4096。

编辑路径在 queued/running/submitted/rejected/failed/interrupted 状态均保留预约；accepted/cancelled 后释放。保留预约不能阻止手工修改、另一个状态库、另一个程序或忽视协议的模型写入。

## 认领与回执

```json
{
  "task_id": "认领得到的 UUID",
  "lease_token": "认领得到的随机 token",
  "summary": "已完成边界检查，发现一处可重现错误，尚未修改",
  "changed_paths": [],
  "checks": [
    {"command": "pytest tests/test_login.py", "outcome": "passed", "detail": "实际输出摘要"},
    {"command": "真实浏览器核验", "outcome": "skipped", "detail": "没有登录态"}
  ],
  "risks": ["需在实际登录态下补验"]
}
```

- `summary` 最多 200,000 字符。checks 每项包含 command、outcome，可选 detail；outcome 仅 passed/failed/skipped。
- lease_token 只在成功认领时返回，其他查询隐藏它。它是同本机协作的 fencing token，不是隔离 OS 同用户恶意进程的认证系统。
- 租约过期转 interrupted；不重新排队。旧执行者失去提交和心跳资格。
- 接单方不能接受自己的回执。各端可以查看本项目任务，但不能代替参与方写消息或变更状态。
- `skipped` 不冒充通过；服务允许派单者在明确知悉跳过项后接受，是否必须补验由验收标准决定。

## 验收、返工与两轮熔断

0.5 起，`task_decide` 的 `expected_attempt` 是必填正整数。核验 `task_result` 或 `task_get` 返回的回执时，保留该次响应顶层的 `attempt`。例如核验过第 2 轮后可调用以下参数。

```json
{
  "task_id": "任务 UUID",
  "expected_attempt": 2,
  "decision": "accept",
  "reason": "已核对本轮改动与测试结果"
}
```

接受和拒绝都在写事务中比对轮次。另一个窗口若已推进任务，旧决定会收到 `STALE_ATTEMPT`，必须重新获取并核验回执，不能直接替换参数重试。

`task_decide reject` → `task_followup` → peer 再认领或显式 dispatch。

审查模式 review 的第二次拒绝后，followup 报 `REVIEW_LIMIT`。服务不提供自动绕过按钮；应报告争议与证据，交用户决定。它不能阻止一个不遵守规则的客户端新建另一任务，所以工作流同样明确禁止用新 ID 绕过。

`accepted` 后追加同范围工作也可 followup；如果其范围已被其他任务预约则拒绝，不能凭旧任务抢回路径。

## 异常与恢复

| 代码/状态 | 含义 | 下一步 |
|---|---|---|
| PROJECT_MISMATCH | 状态库或桌面项目不属于当前绝对目录 | 修正配置/打开正确项目；不猜测 |
| SCOPE_CONFLICT | 编辑子树已预约 | 等待收口，或隔离 worktree；停止旧执行者后才能取消 |
| LEASE_INVALID / interrupted | 租约过期/取消/已被替换 | 停止旧工作，不自动认领或重放 |
| ADAPTER_DISABLED / EDIT_DISABLED | 自动执行/编辑未获操作者启用 | 报告缺失配置；由操作者决定启用，不静默降级为人工 peer |
| DEPTH_LIMIT | 自动 worker 尝试新建/派发下游，或超出人工子任务深度 | 停止转派，向主控返回结果 |
| failed | CLI 退出、输出超限、回执不合法或桥接故障 | 核查提供者和本地改动，不自动重试 |
| DELIVERY_UNCERTAIN / interrupted | 桌面可能已经收到消息，但无法确认本轮结果 | 到桌面查已有会话，不重发 |
| REVIEW_LIMIT | 两轮审查拒绝 | 交用户裁决 |
| CHECKS_FAILED | 回执含真实失败检查 | 修复并重新提交，不能直接接受 |
| STALE_ATTEMPT | 验收轮次过期 | 重新读取并核验当前回执 |
| PARENT_INACTIVE | 原父任务轮次未在人工接单中 | 停止该子任务，核对父任务的状态与轮次 |
| SESSION_MISSING | CLI 缺少有效会话标识，或旧自动任务缺少续聊标识 | 核对原提供者会话，禁止自动新开 |
| SESSION_MISMATCH | 续聊返回了不同会话 | 保留原 ID，人工核实投递，桌面任务按 interrupted 处理 |
| INVALID_POLICY | 策略版本/字段/权限/路径无效 | 修正私有配置后重启；不回退成更宽权限 |
| POLICY_DENIED | 出站目标、模式或通道不在白名单 | 操作者决定是否调整，不接受模型自报豁免 |
| OPEN_TASK_LIMIT | 未收口任务超过策略限制 | 核验后收口既有任务，不盲目取消/验收 |
| DISPATCH_LIMIT | 滚动窗口预留次数耗尽 | 报告等待秒数，不自动重试或换状态库 |

CLI worker 总超时 1..3600 秒（默认 600），输出总量上限 2 MiB，超限失败，不截断后假装成功。
桌面单次桥接 RPC 上限 30 秒且受整个 worker 超时约束。超时/取消只关闭本包启动的 Bridge 进程，不操控已运行的桌面模型。

## 三种 CLI 适配

`task_create(target="claude"|"codex"|"antigravity")` 后，派单端用 `task_dispatch(transport="cli")` 启动对应配置项；Antigravity 的本机命令名为 `agy`，配置键仍为 `antigravity`。

- Claude：JSON result，session_id 通过 --resume 续聊。
- Codex：JSONL turn.completed，thread_id 通过 exec resume 续聊。
- Antigravity：--input-format stream-json / --output-format stream-json，使用 `{"event":"user","message":{"role":"user","content":"任务正文"}}` 经 stdin 输入；--print 的参数为空字符串，不将正文放入命令行。
- Antigravity 最终帧为 `{"event":"result","result":{"status":"SUCCESS","conversation_id":"...","response":"回执 JSON 文本"}}`，保存 conversation_id 并用 --conversation 续聊。ERROR、缺失最终帧或无法解析的回执均不能提交成功。
- Antigravity plan/review 映射 --mode plan，edit 映射 --mode accept-edits；始终使用 --sandbox，edit 仍需 allow_edit 单独授权。
- Antigravity 的 `-p -` 并不代表从 stdin 读普通提示词；不要按 Claude/Codex 的 stdin 约定猜测。

## MCP 协议

stdio JSON-RPC，每行一个 JSON，请求最大 1 MiB。正常 stdout 只有协议帧，诊断信息去 stderr，工具业务错误以 `isError=true` 返回。

协商版本：2025-11-25、2025-06-18、2025-03-26、2024-11-05；未知请求版本返回本服务最高支持版本。

除 tools 外还提供：

- Prompt：`collaborate`，中文协作规范。
- Resource：`peercall://project`，当前项目与身份。
- Resource：`peercall://inbox`，本端待办摘要。

没有 HTTP listener、远程认证、SSE 推送、任务自动订阅、后台轮询或自动唤醒模型。
