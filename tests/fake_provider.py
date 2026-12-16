"""Test-only external process: exercises real pipes, flags, failures and cancellation.
Not an LLM; never contacts a provider. Contract checks fail loudly on wrong argv.
"""
import json
import os
import pathlib
import sys
import time

provider = sys.argv[1]
args = sys.argv[2:]
SESSION = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
receipt = {"summary": "API audited", "changed_paths": [],
           "checks": [{"command": "fixture check", "outcome": "passed"}], "risks": []}

if provider in ("antigravity", "antigravity_error"):
    assert "--sandbox" in args and "--disable-slash-commands" in args
    assert args[args.index("--mode") + 1] == "plan"
    assert args[args.index("--input-format") + 1] == "stream-json"
    assert args[args.index("--output-format") + 1] == "stream-json"
    assert args[args.index("--print") + 1] == ""
    assert "--dangerously-skip-permissions" not in args
    message = json.loads(sys.stdin.read())
    assert message["event"] == "user" and message["message"]["role"] == "user"
    assert "Audit" in message["message"]["content"]
    if "--conversation" in args:
        assert args[args.index("--conversation") + 1] == SESSION
        receipt["summary"] = "Same Antigravity conversation resumed"
    print(json.dumps({"event": "init", "conversation_id": SESSION}))
    print(json.dumps({"event": "result", "result": {"conversation_id": SESSION,
                     "status": "ERROR" if provider == "antigravity_error" else "SUCCESS",
                     "response": json.dumps(receipt), "num_turns": 1}}))
    sys.exit(0)

if provider in ("claude", "codex", "slow", "invalid", "overflow", "crash", "missing_session", "changed_session"):
    prompt = sys.stdin.read()
    if provider == "slow":
        print("started", flush=True)
        time.sleep(30)
    elif provider == "overflow":
        print("x" * 2_200_000, flush=True)
    elif provider == "crash":
        print("provider unavailable", file=sys.stderr)
        sys.exit(7)
    elif provider == "invalid":
        print(json.dumps({"type": "result", "result": "not a receipt", "session_id": SESSION}))
    elif provider == "claude":
        assert "--strict-mcp-config" in args and "--permission-mode" in args
        assert "CLAUDECODE" not in os.environ, "Nested-session guard leaked into explicitly authorized worker"
        assert "Read,Glob,Grep" in args
        assert "--dangerously-skip-permissions" not in args
        assert "Audit" in prompt
        if "--resume" in args:
            assert args[args.index("--resume") + 1] == SESSION
        print(json.dumps({"type": "result", "is_error": False, "result": json.dumps(receipt), "session_id": SESSION}))
    else:
        assert "-s" in args and args[args.index("-s") + 1] == "read-only"
        assert "--ignore-user-config" in args and "--json" in args
        assert "--skip-git-repo-check" in args, "Explicit project binding must also work outside Git repositories"
        assert "--dangerously-bypass-approvals-and-sandbox" not in args
        if provider == "changed_session" and "resume" in args:
            assert args[args.index("resume") + 1] == SESSION
            SESSION = "11111111-2222-4333-8444-555555555555"
        if provider != "missing_session":
            print(json.dumps({"type": "thread.started", "thread_id": SESSION}))
        print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(receipt)}}))
        print(json.dumps({"type": "turn.completed"}))
    sys.exit(0)

# Reference-style MCP desktop bridge; writes actual received args for assertions.
project = args[0]
log = pathlib.Path(args[1])
for line in sys.stdin:
    request = json.loads(line)
    if "id" not in request:
        continue
    method = request["method"]
    if method == "initialize":
        value = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}},
                 "serverInfo": {"name": "fixture", "version": "1"}}
    else:
        tool = request["params"]["name"]
        params = request["params"].get("arguments", {})
        with log.open("a") as f:
            f.write(json.dumps({"tool": tool, "args": params}) + "\n")
        if tool == "codex_resolve_project":
            value = {"matched": provider != "mismatch", "projectName": "fixture-project"}
        elif tool == "codex_threads":
            value = [{"threadId": SESSION, "project": "fixture-project", "cwd": project}]
        elif tool in ("codex_new", "codex_send"):
            if provider == "wrong_thread" and tool == "codex_send":
                SESSION = "11111111-2222-4333-8444-555555555555"
            value = {"threadId": None if provider == "uncertain" else SESSION, "sentAt": "2026-12-07T01:00:00Z"}
        elif tool == "codex_result":
            value = {"status": "done", "messages": [{"role": "assistant", "text": json.dumps(receipt), "final": True}], "images": []}
        else:
            value = {}
        value = {"content": [{"type": "text", "text": json.dumps(value)}]}
    print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": value}), flush=True)
    if provider == "notreading" and method == "tools/call" and tool == "codex_threads":
        time.sleep(4)  # The next large write must still obey the worker deadline.
