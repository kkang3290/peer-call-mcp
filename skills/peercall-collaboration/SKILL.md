---
name: peercall-collaboration
description: 使用 PeerCall MCP 在 Claude Code、Codex、Antigravity 间派单、接单、回收、验收与原任务返工。用于明确需要跨客户端独立交付的协作，不用于给普通小改附加多模型流程。
---

# 各端协作

使用 MCP `peercall`，先 `hub_status`。当前连接是一个主控，controller/client 由 `--client` 固定，只能调用 peers 中其他协作者；结果回当前主控，不做各端循环互派。自动 worker 不能新建或派发下游任务。

## 派单端

1. 把任务拆成可独立验收的最小工作。不需要第二端时直接完成，不空转派单。
2. `task_create`：
   - `target`: claude / codex / antigravity，不能给自己派单。
   - `title`、`instruction`：目标、必要客观背景、约束、交付物。
   - `acceptance`：具体可检查标准。
   - `mode`: plan / review / edit，默认 review。
   - `scopes`: edit 必填、相对于项目的精确路径；禁止整仓根路径、隐藏目录、穿越与逃逸 symlink。
   - `idempotency_key`：给一次派单稳定键；重复请求不能换不同正文。
3. 创建任务不会启动模型。用户要求调用/委派且目标在 configured_peers 中时，继续 `task_dispatch(transport="cli")`，不要停在排队，也不额外让用户手工接单。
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
- 仅人工 peer 接单流程保留一层只读子任务，自动 CLI worker 不得创建下游任务；子任务收口后父任务才能提交。可写隔离使用不同 worktree 的独立项目中枢。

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
