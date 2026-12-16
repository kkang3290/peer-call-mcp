"""Exercise the actual stdio process, not just the transport implementation."""
import os
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = (pathlib.Path(self.tmp.name) / "project").resolve()
        self.project.mkdir()
        self.state = pathlib.Path(self.tmp.name) / "state"
        self.cmd = [sys.executable, "-I", str(ROOT / "peer_call_mcp.py"), "--project", str(self.project),
                    "--state", str(self.state), "--client", "claude"]

    def run_frames(self, frames):
        data = b"\n".join(f if isinstance(f, bytes) else json.dumps(f).encode() for f in frames) + b"\n"
        result = subprocess.run(self.cmd + ["serve"], input=data, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertTrue(result.stdout.strip(), "Missing MCP stdio responses")
        return [json.loads(line) for line in result.stdout.splitlines()]

    def init(self, version="2025-11-25"):
        return [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": version, "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"}]

    def test_initialize_tools_and_call_work_without_stdout_noise(self):
        replies = self.run_frames(self.init() + [
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "task_create", "arguments": {
                "target": "codex", "title": "Audit", "instruction": "Check boundaries"}}}])
        self.assertEqual([r["id"] for r in replies], [1, 2, 3])
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-11-25")
        tools = {t["name"]: t for t in replies[1]["result"]["tools"]}
        self.assertIn("task_dispatch", tools)
        self.assertFalse(tools["task_create"]["inputSchema"]["additionalProperties"])
        self.assertEqual(replies[2]["result"]["structuredContent"]["status"], "queued")
        self.assertIn("content", replies[2]["result"])

    def test_public_identity_and_resources_use_peercall_namespace(self):
        replies = self.run_frames(self.init() + [
            {"jsonrpc": "2.0", "id": 2, "method": "resources/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "hub_status"}}])
        self.assertEqual(replies[0]["result"]["serverInfo"]["name"], "peer-call-mcp")
        self.assertEqual({r["uri"] for r in replies[1]["result"]["resources"]},
                         {"peercall://project", "peercall://inbox"})
        self.assertEqual(replies[2]["result"]["structuredContent"]["delegation_policy"],
                         "one-controller-many-peers; delegated workers cannot re-delegate")

    def test_default_state_uses_peercall_directory(self):
        home = pathlib.Path(self.tmp.name) / "home"
        command = self.cmd.copy()
        i = command.index("--state")
        del command[i:i + 2]
        result = subprocess.run(command + ["doctor"], capture_output=True, text=True,
                                env=dict(os.environ, HOME=str(home)), timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        state = pathlib.Path(json.loads(result.stdout)["hub"]["state"])
        self.assertEqual(state.parent, (home / ".local/state/peer-call-mcp").resolve())

    def test_project_case_aliases_share_default_state_only_on_insensitive_volumes(self):
        alias = self.project.with_name("PROJECT")
        insensitive = alias.exists()
        alias.mkdir(exist_ok=True)
        home = pathlib.Path(self.tmp.name) / "home"
        def status(project):
            command = [*self.cmd[:3], "--project", str(project), "call", "hub_status"]
            result = subprocess.run(command, env=dict(os.environ, HOME=str(home)), capture_output=True,
                                    text=True, check=True, timeout=10)
            return json.loads(result.stdout)
        first, second = status(self.project), status(alias)
        self.assertEqual(first["state"] == second["state"], insensitive)
        self.assertEqual(first["project"] == second["project"], insensitive)

    def test_codex_toml_roundtrips_non_bmp_project_paths(self):
        import tomllib
        project = self.project / "Demo🎯"
        project.mkdir()
        output = self.project / "generated"
        command = [*self.cmd[:3], "--project", str(project), "config", "--output", str(output)]
        subprocess.run(command, capture_output=True, check=True, timeout=10)
        try:
            args = tomllib.loads((output / "codex.toml").read_text())["mcp_servers"]["peercall"]["args"]
        except tomllib.TOMLDecodeError as exc:
            self.fail(str(exc))
        self.assertEqual(args[args.index("--project") + 1], str(project))

    def test_each_controller_advertises_only_the_other_two_targets(self):
        for client, expected in [("claude", ["codex", "antigravity"]),
                                 ("codex", ["claude", "antigravity"]),
                                 ("antigravity", ["claude", "codex"])]:
            with self.subTest(client=client):
                self.cmd[-1] = client
                replies = self.run_frames(self.init() + [
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                    {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "hub_status"}}])
                tools = {t["name"]: t for t in replies[1]["result"]["tools"]}
                self.assertEqual(tools["task_create"]["inputSchema"]["properties"]["target"]["enum"], expected)
                status = replies[2]["result"]["structuredContent"]
                self.assertEqual(status.get("controller"), client)
                self.assertEqual(status.get("peers"), expected)

    def test_malformed_json_unknown_methods_and_tool_validation_are_distinct(self):
        replies = self.run_frames(self.init() + [b"{broken", {"jsonrpc": "2.0", "id": 2, "method": "nope"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "task_create", "arguments": {
                "target": "codex", "title": "Audit", "instruction": "x", "unexpected": True}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "task_list"}}])
        self.assertEqual(replies[1]["error"]["code"], -32700)
        self.assertEqual(replies[2]["error"]["code"], -32601)
        self.assertTrue(replies[3]["result"]["isError"])
        self.assertEqual(replies[4]["result"]["structuredContent"], {"items": []})

    def test_oversized_frames_are_drained_and_next_request_still_works(self):
        replies = self.run_frames(self.init() + [b"x" * 1_100_000,
                                                {"jsonrpc": "2.0", "id": 2, "method": "ping"}])
        self.assertIn("error", replies[1])
        self.assertEqual(replies[2]["result"], {})

    def test_unsupported_version_negotiates_and_notifications_do_not_reply(self):
        replies = self.run_frames(self.init("2099-01-01") + [
            {"jsonrpc": "2.0", "method": "something/unknown"},
            {"jsonrpc": "2.0", "id": 2, "method": "ping"}])
        self.assertEqual(len(replies), 2)
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-11-25")

    def test_prompt_and_resources_offer_real_project_context(self):
        replies = self.run_frames(self.init() + [
            {"jsonrpc": "2.0", "id": 2, "method": "prompts/get", "params": {"name": "collaborate"}},
            {"jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": {"uri": "peercall://project"}}])
        self.assertIn("task_inbox", replies[1]["result"]["messages"][0]["content"]["text"])
        resource = json.loads(replies[2]["result"]["contents"][0]["text"])
        self.assertEqual(resource["project"], str(self.project))
        self.assertEqual(resource["client"], "claude")

    def test_doctor_finds_ag_cli_in_local_bin_even_when_not_on_path(self):
        home = pathlib.Path(self.tmp.name) / "home"
        binary = home / ".local/bin/agy"
        binary.parent.mkdir(parents=True)
        binary.write_text("#!/bin/sh\nexit 0\n")
        binary.chmod(0o700)
        env = dict(os.environ, HOME=str(home), PATH="/usr/bin:/bin")
        result = subprocess.run(self.cmd + ["doctor"], capture_output=True, text=True, env=env, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["executables"].get("agy"), str(binary))

    def test_generate_three_configs_is_non_destructive_and_commands_start(self):
        output = pathlib.Path(self.tmp.name) / "configs"
        result = subprocess.run(self.cmd + ["config", "--output", str(output)], capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        for name in ["claude", "antigravity"]:
            config = json.loads((output / (name + ".json")).read_text())
            server = config["mcpServers"]["peercall"]
            r = subprocess.run([server["command"], *server["args"][:-1], "call", "hub_status", "{}"],
                               capture_output=True, timeout=10)
            self.assertEqual(r.returncode, 0, r.stderr.decode())
            self.assertEqual(json.loads(r.stdout)["client"], name)
        import tomllib
        config = tomllib.loads((output / "codex.toml").read_text())
        self.assertIn("peercall", config["mcp_servers"])
        (output / "claude.json").write_text("custom")
        result = subprocess.run(self.cmd + ["config", "--output", str(output)], capture_output=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((output / "claude.json").read_text(), "custom")


if __name__ == "__main__":
    unittest.main()
