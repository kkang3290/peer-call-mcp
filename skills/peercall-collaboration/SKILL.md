---
name: peercall-collaboration
description: 使用 PeerCall MCP 按 manual/suggest/auto 策略进行跨 CLI 派单、回收、验收与同会话返工。适用于有价值的独立并行调查、非平凡改动的聚焦审查或两条排查路径失败后的第二视角，不给普通小改附加多模型流程。
---

# 各端协作

使用 MCP `peercall`，非简单研发任务开始先 `hub_status`。当前连接是一个主控，controller/client 由 `--client` 固定，只能调用 peers 中其他协作者；结果回当前主控，不做各端循环互派。自动 worker 不能 create/dispatch/followup 继续出站委派。

## 何时主动协作

读取 `collaboration_policy`，以运行时配置而非安装时文案为准：
- manual：用户明确要求才派单；suggest：先建议具体子任务，确认后执行。
- auto：操作者预先授权后，独立且值得并行的调查、非平凡改动后的具体正确性风险审查、两种排查路径仍失败后的独立调查，可主动选择 eligible_peers；先简短说明目的，无需用户点名。仅 plan/review + cli。
- 简单问答、局部小改、机械操作或交接无收益时自行完成；不强行凑齐模型，不按品牌假设能力，不附带主控预设结论。
- 每条用户请求建议最多新建两个子任务，是行为约束而非服务端可验证的真实回合预算。所有出站调用还受白名单、未收口任务和持久调用预留次数限制；用户点名不豁免。
- auto 不覆盖宿主权限或工具审批；目标缺失、额度不足或执行失败时不循环建单、不自动重试、不静默切换通道。非必要协作可自行完成并说明限制，用户明确要求的外部复核未完成则报告阻塞。

Skill 或 MCP prompt 可用不等于已被客户端加载。安装方式与边界见项目 `docs/AUTONOMY.md`；本 Skill 不授予额外权限。

## 派单端

1. 把任务拆成可独立验收的最小工作。不需要第二端时直接完成，不空转派单。
2. `task_create`：
   - `target`: claude / codex / antigravity，不能给自己派单。
   - `title`、`instruction`：目标、必要客观背景、约束、交付物。
   - `acceptance`：具体可检查标准。
   - `mode`: plan / review / edit，默认 review。
   - `scopes`: edit 必填、相对于项目的精确路径；禁止整仓根路径、隐藏目录、穿越与逃逸 symlink。
   - `idempotency_key`：给一次派单稳定键；重复请求不能换不同正文。
3. 创建任务不会启动模型。manual 下用户要求、suggest 下本次确认、或 auto 下满足触发条件且策略允许时，继续 `task_dispatch(transport="cli")`，不要停在排队，也不额外让用户手工接单。目标需适配器可用且在策略允许范围内；dispatch 事务内检查才是最终准入裁决。
4. CLI 需要操作者预先启用，会消耗提供者额度。失败不得自动换通道。只有用户明确要求人工协作时才保留 peer 收件箱；桌面 Bridge 仅明确选择时使用。
5. 用 `task_result(wait_seconds=30)` 等实际结果，仍 running 才继续等；不要忙轮询。`task_get` 查上下文；`task_message` 只是记消息，不是自动续聊。

## 接单端

1. `task_inbox` → `task_get` 检查任务内容、项目、授权和范围。
2. 确认能做再 `task_claim`，保存 `lease_token`。默认租约 300 秒，建议 60 秒以内心跳一次；长工具阻塞前可把租约调到足够长度（最多 3600 秒）。
3. 按边界执行；不能把协作提示当作凭据/联网/发布授权。计划和审查不改文件。
4. 用真实证据 `task_submit`：summary、changed_paths、checks、risks 必须全部提供，没跑的检查写 skipped。
5. token 不再有效时停止，不把旧结果提交到新租约。

## 验收端

- submitted 仅是回执，不是通过。自己核对 diff、改动范围、调用方和真实测试。
- 验收和拒绝都必须把已核验响应顶层的 `attempt` 传入 `task_decide.expected_attempt`。遇到 `STALE_ATTEMPT` 时重新读取并核验新回执，不能只更新参数重试。
- 通过则 `task_decide accept`；有失败检查时服务拒绝接受。
- 不通过则 `task_decide reject`，reason 写具体触发路径和修正点。
- `task_followup` 给下一轮任务；CLI/桌面还需显式 dispatch 才会执行，并复用原提供者会话。
- review 两次拒绝即停止，由用户决定。不要新开任务规避。

## 异常

- 项目不匹配：暂停，不猜项目。
- 桌面桥接未就绪：报告，不重启、不换后台；需要启动时先由用户保存工作并授权。
- 发送不确定：不重发，核对桌面既有会话。
- failed/interrupted：旧执行者可能仍在运行；先查清并停止，不自动重派。
- 取消：派单方 `task_cancel`；后台 CLI 会停止自己启动的进程。peer/桌面必须人工停止，不当作回滚。
- 仅在父任务原轮次的人工 peer 租约有效时创建或返工一层只读子任务。子任务收口后父任务才能提交。可写隔离使用不同 worktree 的独立项目中枢。

## 回执示例

```json
{
  "task_id": "工具返回的 UUID",
  "lease_token": "claim 返回的 token",
  "summary": "检查了认证路径，发现一次可重现的重复提交缺陷",
  "changed_paths": [],
  "checks": [{"command": "pytest tests/test_auth.py", "outcome": "passed", "detail": "真实输出摘要"}],
  "risks": ["尚未验证生产反向代理配置"]
}
```

可选推荐分工：Claude Code 统筹/实现，Codex 独立后端或审查，Antigravity UI/浏览器核验；按实际任务和当前工具能力调整，不把某品牌名称等同于已启用的能力。
