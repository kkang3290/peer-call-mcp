"""Policy admission uses real SQLite and controlled provider subprocesses, never models."""
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

import test_hub as support
from test_hub import ROOT, m


class PolicyTests(unittest.TestCase):
    peer = support.HubTests.peer
    task = support.HubTests.task
    submit = support.HubTests.submit

    def setUp(self):
        support.HubTests.setUp(self)
        self.policy_path = self.root / "policy.json"

    def policy(self, **changes):
        value = dict(version=1, mode="auto", allowed_modes=["plan", "review"],
                     allowed_transports=["cli"], max_open_tasks=2,
                     max_dispatches_per_window=6, window_seconds=3600)
        value.update(changes)
        self.policy_path.write_text(json.dumps(value))
        self.policy_path.chmod(0o600)
        return self.policy_path

    def limited(self, client="claude", **changes):
        return m.Hub(self.project, self.state, client, policy=self.policy(**changes))

    def configured(self, **changes):
        adapters = self.root / "adapters.json"
        adapters.write_text(json.dumps({target: dict(
            enabled=True, allow_edit=True, timeout_seconds=10,
            command=[sys.executable, "-I", str(ROOT / "tests/fake_provider.py"), target])
            for target in m.CLIENTS}))
        return m.Hub(self.project, self.state, "claude", adapters=adapters,
                     policy=self.policy(**changes))

    def wait_done(self, hub, task_id):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            task = hub.get(task_id)
            if task["status"] != "running":
                return task
            time.sleep(0.03)
        self.fail("Controlled worker did not finish")

    def test_legacy_status_keeps_manual_and_unlimited_explicit_delegation(self):
        status = self.hub.status()
        self.assertIn("collaboration_policy", status)
        policy = status["collaboration_policy"]
        self.assertEqual(policy["mode"], "manual")
        self.assertFalse(policy["configured"])
        self.assertIsNone(policy["max_open_tasks"])
        self.assertEqual(policy["allowed_modes"], ["plan", "review", "edit"])
        for i in range(3):
            self.task(title=str(i))

    def test_policy_blocks_edits_even_when_user_calls_explicitly(self):
        hub = self.limited()
        with self.assertRaisesRegex(m.Fault, "POLICY_DENIED"):
            hub.create("codex", "Edit", "Change file", mode="edit", scopes=["src"])
        self.assertEqual(hub.list_tasks(), [])

    def test_invalid_policy_never_creates_state(self):
        invalid = [{"version": True}, {"version": 2}, {"mode": "unknown"},
                   {"max_open_tasks": True}, {"max_open_tasks": 0},
                   {"max_dispatches_per_window": -1}, {"window_seconds": 0},
                   {"allowed_modes": ["unknown"]}, {"allowed_modes": "review"},
                   {"allowed_targets": ["bogus"]}, {"allowed_transports": ["peer"]},
                   {"unexpected": True}, {"mode": "auto", "allowed_modes": ["edit"]},
                   {"mode": "auto", "allowed_transports": ["codex_desktop"]}]
        for index, changes in enumerate(invalid):
            with self.subTest(changes=changes):
                state = self.root / f"invalid-{index}"
                with self.assertRaisesRegex(m.Fault, "INVALID_POLICY"):
                    m.Hub(self.project, state, "claude", policy=self.policy(**changes))
                self.assertFalse(state.exists())

    def test_policy_rejects_malformed_oversize_symlink_public_and_project_files(self):
        path = self.policy()
        for payload in ["{broken", "[1]", " " * 65_537]:
            with self.subTest(payload=payload[:16]):
                path.write_text(payload)
                with self.assertRaisesRegex(m.Fault, "INVALID_POLICY"):
                    m.Hub(self.project, self.state, "claude", policy=path)
        self.policy()
        alias = self.root / "policy-link.json"
        alias.symlink_to(path)
        with self.assertRaisesRegex(m.Fault, "INVALID_POLICY"):
            m.Hub(self.project, self.state, "claude", policy=alias)
        path.chmod(0o644)
        with self.assertRaisesRegex(m.Fault, "INVALID_POLICY"):
            m.Hub(self.project, self.state, "claude", policy=path)
        inside = self.project / "policy.json"
        inside.write_text('{"version":1}')
        inside.chmod(0o600)
        with self.assertRaisesRegex(m.Fault, "INVALID_POLICY"):
            m.Hub(self.project, self.state, "claude", policy=inside)

    def test_minimal_policy_is_manual_with_finite_readonly_defaults(self):
        self.policy_path.write_text('{"version":1}')
        self.policy_path.chmod(0o600)
        hub = m.Hub(self.project, self.state, "claude", policy=self.policy_path)
        policy = hub.status()["collaboration_policy"]
        self.assertEqual(policy["mode"], "manual")
        self.assertEqual(policy["max_open_tasks"], 2)
        with self.assertRaisesRegex(m.Fault, "POLICY_DENIED"):
            hub.create("codex", "Edit", "Change src", mode="edit", scopes=["src"])

    def test_all_behavior_modes_enforce_the_same_task_limit(self):
        for mode in ("manual", "suggest", "auto"):
            with self.subTest(mode=mode):
                hub = m.Hub(self.project, self.root / mode, "claude", policy=self.policy(mode=mode))
                hub.create("codex", "One", "Read")
                hub.create("codex", "Two", "Read")
                with self.assertRaisesRegex(m.Fault, "OPEN_TASK_LIMIT"):
                    hub.create("codex", "Three", "Read")

    def test_open_limit_is_atomic_and_idempotent_create_does_not_take_another_slot(self):
        hub = self.limited(max_open_tasks=1)
        def create(index):
            other = m.Hub(self.project, self.state, "claude", policy=self.policy_path)
            try:
                return other.create("codex", str(index), "Read")["id"]
            except m.Fault as error:
                self.assertIn("OPEN_TASK_LIMIT", str(error))
                return None
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            ids = [value for value in pool.map(create, range(6)) if value]
        self.assertEqual(len(ids), 1)
        hub.cancel(ids[0], "Checked; no worker was started")
        task = hub.create("codex", "Stable", "Read", idempotency_key="stable")
        self.assertEqual(hub.create("codex", "Stable", "Read", idempotency_key="stable")["id"], task["id"])
        with self.assertRaisesRegex(m.Fault, "IDEMPOTENCY_CONFLICT"):
            hub.create("codex", "Different", "Read", idempotency_key="stable")

    def test_failed_and_submitted_work_hold_slots_until_closed(self):
        hub = self.limited(max_open_tasks=1)
        task = hub.create("codex", "One", "Read")
        claim = self.peer("codex").claim(task["id"])
        self.peer("codex").worker_fail(task["id"], claim["lease_token"], "Controlled failure")
        with self.assertRaisesRegex(m.Fault, "OPEN_TASK_LIMIT"):
            hub.create("codex", "Two", "Read")
        hub.cancel(task["id"], "Confirmed worker stopped")
        second = hub.create("codex", "Two", "Read")
        self.submit(self.peer("codex"), second)
        with self.assertRaisesRegex(m.Fault, "OPEN_TASK_LIMIT"):
            hub.create("codex", "Three", "Read")
        hub.decide(second["id"], "accept", "Verified", expected_attempt=1)
        hub.create("codex", "Three", "Read")

    def test_followup_reopening_an_accepted_task_needs_a_slot(self):
        hub = self.limited(max_open_tasks=1)
        task = hub.create("codex", "One", "Read")
        self.submit(self.peer("codex"), task)
        hub.decide(task["id"], "accept", "Verified", expected_attempt=1)
        blocker = hub.create("codex", "Two", "Read")
        with self.assertRaisesRegex(m.Fault, "OPEN_TASK_LIMIT"):
            hub.followup(task["id"], "Read another case")
        self.assertEqual(hub.get(task["id"])["status"], "accepted")
        hub.cancel(blocker["id"], "No work started")
        hub.followup(task["id"], "Read another case")
        self.submit(self.peer("codex"), task)
        hub.decide(task["id"], "reject", "Inspect another case", expected_attempt=2)
        self.assertEqual(hub.followup(task["id"], "Read final case")["status"], "queued")

    def test_policy_snapshot_survives_file_replacement_until_restart(self):
        hub = self.limited(allowed_targets=["codex"])
        self.policy(allowed_targets=["antigravity"])
        hub.create("codex", "Old snapshot", "Read")
        with self.assertRaisesRegex(m.Fault, "POLICY_DENIED"):
            hub.create("antigravity", "Not allowed yet", "Read")
        restarted = m.Hub(self.project, self.state, "claude", policy=self.policy_path)
        restarted.create("antigravity", "New snapshot", "Read")

    def test_incoming_peer_work_is_not_filtered_by_receivers_outgoing_policy(self):
        receiver = self.limited(client="codex", allowed_targets=["antigravity"])
        task = self.task()
        claim = receiver.claim(task["id"])
        done = receiver.submit(task["id"], claim["lease_token"], summary="Read", changed_paths=[], checks=[], risks=[])
        self.assertEqual(done["status"], "submitted")
        with self.assertRaisesRegex(m.Fault, "POLICY_DENIED"):
            receiver.create("claude", "Forbidden outgoing", "Read")

    def test_worker_cannot_reactivate_old_delegations(self):
        task = self.task()
        self.submit(self.peer("codex"), task)
        self.hub.decide(task["id"], "accept", "Verified", expected_attempt=1)
        with patch.dict(os.environ, {"PEERCALL_WORKER": "1"}):
            with self.assertRaisesRegex(m.Fault, "DEPTH_LIMIT"):
                self.hub.followup(task["id"], "Do more")
        self.assertEqual(self.hub.get(task["id"])["status"], "accepted")

    def test_status_distinguishes_adapter_readiness_from_allowed_targets(self):
        hub = self.configured(allowed_targets=["codex"])
        status = hub.status()
        self.assertEqual(status["configured_peers"], ["codex", "antigravity"])
        self.assertEqual(status["collaboration_policy"]["eligible_peers"], ["codex"])
        with patch.dict(os.environ, {"PEERCALL_WORKER": "1"}):
            policy = hub.status()["collaboration_policy"]
        self.assertTrue(policy["worker_context"])
        self.assertFalse(policy["autonomous_ready"])

    def test_dispatch_uses_controller_snapshot_and_worker_does_not_reread_policy(self):
        hub = self.configured(allowed_targets=["codex"])
        task = hub.create("codex", "Read", "Inspect API")
        self.policy_path.unlink()
        hub.dispatch(task["id"], "cli")
        done = self.wait_done(hub, task["id"])
        self.assertEqual(done["status"], "submitted", done)
        self.assertEqual(hub.status()["collaboration_policy"]["dispatches_used"], 1)
        self.assertEqual(hub.status()["collaboration_policy"]["open_tasks"], 1)

    def test_dispatch_limit_counts_followup_failed_spawn_and_survives_restart(self):
        hub = self.configured(max_dispatches_per_window=2)
        task = hub.create("codex", "Read", "Inspect API")
        hub.dispatch(task["id"], "cli")
        done = self.wait_done(hub, task["id"])
        self.assertEqual(done["status"], "submitted", done)
        hub.decide(task["id"], "accept", "Verified", expected_attempt=1)
        hub.followup(task["id"], "Inspect more")
        # Popen is the external side-effect boundary. The real transaction/claim remains intact.
        with patch.object(m.subprocess, "Popen", side_effect=OSError("controlled spawn failure")):
            with self.assertRaisesRegex(m.Fault, "WORKER_START_FAILED"):
                hub.dispatch(task["id"], "cli")
        hub.cancel(task["id"], "Confirmed no new process was started")
        restarted = m.Hub(self.project, self.state, "claude", adapters=hub.adapters, policy=self.policy_path)
        other = restarted.create("antigravity", "Read", "Inspect API")
        with self.assertRaisesRegex(m.Fault, "DISPATCH_LIMIT"):
            restarted.dispatch(other["id"], "cli")
        self.assertEqual(restarted.get(other["id"])["status"], "queued")
        policy = restarted.status()["collaboration_policy"]
        self.assertEqual(policy["dispatches_used"], 2)
        self.assertGreater(policy["retry_after_seconds"], 0)

    def test_dispatch_limit_is_atomic_across_callers(self):
        hub = self.configured(max_dispatches_per_window=1)
        tasks = [hub.create("codex", "Audit One", "Read"), hub.create("antigravity", "Audit Two", "Read")]
        def dispatch(task):
            caller = m.Hub(self.project, self.state, "claude", adapters=hub.adapters, policy=self.policy_path)
            try:
                caller.dispatch(task["id"], "cli")
                return True
            except m.Fault as error:
                self.assertIn("DISPATCH_LIMIT", str(error))
                return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(dispatch, tasks))
        self.assertEqual(results.count(True), 1)
        for task in tasks:
            done = self.wait_done(hub, task["id"])
            self.assertIn(done["status"], ("queued", "submitted"), done)
        self.assertEqual(hub.status()["collaboration_policy"]["dispatches_used"], 1)

    def test_legacy_history_counts_requester_and_event_transport_not_current_task(self):
        hub = self.configured(max_dispatches_per_window=1)
        legacy = m.Hub(self.project, self.state, "claude", adapters=hub.adapters)
        task = legacy.create("codex", "Legacy", "Read")
        legacy.dispatch(task["id"], "cli")
        done = self.wait_done(legacy, task["id"])
        self.assertEqual(done["status"], "submitted", done)
        legacy.decide(task["id"], "accept", "Verified", expected_attempt=1)
        legacy.followup(task["id"], "Manual continuation")
        manual = self.peer("codex").claim(task["id"])
        self.peer("codex").submit(task["id"], manual["lease_token"], summary="Read", changed_paths=[], checks=[], risks=[])
        legacy.decide(task["id"], "accept", "Verified manual continuation", expected_attempt=2)
        self.assertEqual(hub.status()["collaboration_policy"]["dispatches_used"], 1)
        receiver = m.Hub(self.project, self.state, "codex", policy=self.policy_path)
        self.assertEqual(receiver.status()["collaboration_policy"]["dispatches_used"], 0)
        other = hub.create("antigravity", "Blocked", "Read")
        with self.assertRaisesRegex(m.Fault, "DISPATCH_LIMIT"):
            hub.dispatch(other["id"], "cli")

    def test_expired_window_releases_dispatch_allowance(self):
        hub = self.configured(max_dispatches_per_window=1)
        task = hub.create("codex", "One", "Read")
        hub.dispatch(task["id"], "cli")
        self.assertEqual(self.wait_done(hub, task["id"])["status"], "submitted")
        hub.decide(task["id"], "accept", "Verified", expected_attempt=1)
        with hub.connect(write=True) as db:
            db.execute("UPDATE events SET at=? WHERE kind='claimed'", (time.time() - 3601,))
        second = hub.create("codex", "Two", "Read")
        hub.dispatch(second["id"], "cli")
        self.assertEqual(self.wait_done(hub, second["id"])["status"], "submitted")
        self.assertEqual(hub.status()["collaboration_policy"]["dispatches_used"], 1)

    def test_legacy_edit_and_desktop_are_rechecked_before_dispatch(self):
        hub = self.configured()
        legacy = m.Hub(self.project, self.state, "claude", adapters=hub.adapters)
        task = legacy.create("codex", "Edit", "Change src", mode="edit", scopes=["src"])
        with self.assertRaisesRegex(m.Fault, "POLICY_DENIED"):
            hub.dispatch(task["id"], "cli")
        with self.assertRaisesRegex(m.Fault, "POLICY_DENIED"):
            hub.dispatch(task["id"], "codex_desktop")
        self.assertEqual(hub.get(task["id"])["status"], "queued")
        self.assertEqual(hub.status()["collaboration_policy"]["dispatches_used"], 0)

    def test_duplicate_dispatch_and_adapter_denial_never_consume_another_reservation(self):
        hub = self.limited()
        task = hub.create("codex", "Read", "Inspect API")
        with self.assertRaisesRegex(m.Fault, "ADAPTER_DISABLED"):
            hub.dispatch(task["id"], "cli")
        self.assertEqual(hub.status()["collaboration_policy"]["dispatches_used"], 0)
        configured = self.configured()
        configured.dispatch(task["id"], "cli")
        with self.assertRaisesRegex(m.Fault, "TASK_BUSY"):
            configured.dispatch(task["id"], "cli")
        self.assertEqual(self.wait_done(configured, task["id"])["status"], "submitted")
        self.assertEqual(configured.status()["collaboration_policy"]["dispatches_used"], 1)

    def test_separate_cli_processes_share_the_last_dispatch_allowance(self):
        hub = self.configured(max_dispatches_per_window=1)
        tasks = [hub.create("codex", "Audit One", "Read"), hub.create("antigravity", "Audit Two", "Read")]
        command = [sys.executable, "-I", str(ROOT / "peer_call_mcp.py"), "--project", str(self.project),
                   "--state", str(self.state), "--client", "claude", "--adapters", str(hub.adapters),
                   "--policy", str(self.policy_path), "call", "task_dispatch"]
        processes = [subprocess.Popen(command + [json.dumps({"task_id": task["id"], "transport": "cli"})],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE) for task in tasks]
        results = []
        for process in processes:
            out, err = process.communicate(timeout=10)
            results.append((process.returncode, out, err))
        self.assertEqual(sorted(code for code, _, _ in results), [0, 1])
        denied = next(err for code, _, err in results if code)
        self.assertIn(b"DISPATCH_LIMIT", denied)
        for task in tasks:
            self.assertIn(self.wait_done(hub, task["id"])["status"], ("queued", "submitted"))
        self.assertEqual(hub.status()["collaboration_policy"]["dispatches_used"], 1)

    def test_manual_policy_can_allow_edits_but_adapter_permission_still_applies(self):
        hub = self.configured(mode="manual", allowed_modes=["edit"])
        task = hub.create("codex", "Edit", "Change src", mode="edit", scopes=["src"])
        adapters = json.loads(hub.adapters.read_text())
        adapters["codex"]["allow_edit"] = False
        hub.adapters.write_text(json.dumps(adapters))
        with self.assertRaisesRegex(m.Fault, "EDIT_DISABLED"):
            hub.dispatch(task["id"], "cli")
        self.assertEqual(hub.get(task["id"])["status"], "queued")
        self.assertEqual(hub.status()["collaboration_policy"]["dispatches_used"], 0)

    def test_manual_desktop_reservation_uses_the_same_dispatch_budget(self):
        hub = self.configured(mode="manual", allowed_transports=["cli", "codex_desktop"], max_dispatches_per_window=1)
        adapters = json.loads(hub.adapters.read_text())
        bridge = [sys.executable, "-I", str(ROOT / "tests/fake_provider.py"), "bridge",
                  str(self.project.resolve()), str(self.root / "bridge.jsonl")]
        adapters["codex_desktop"] = dict(enabled=True, allow_edit=False, timeout_seconds=10,
                                          command=bridge, resolver_command=bridge)
        hub.adapters.write_text(json.dumps(adapters))
        task = hub.create("codex", "Read", "Inspect API")
        hub.dispatch(task["id"], "codex_desktop")
        done = self.wait_done(hub, task["id"])
        self.assertEqual(done["status"], "submitted", done)
        hub.decide(task["id"], "accept", "Verified", expected_attempt=1)
        other = hub.create("codex", "Read", "Inspect API")
        with self.assertRaisesRegex(m.Fault, "DISPATCH_LIMIT"):
            hub.dispatch(other["id"], "cli")
        self.assertEqual(hub.status()["collaboration_policy"]["dispatches_used"], 1)

    def test_existing_overlimit_tasks_must_be_closed_before_dispatch(self):
        hub = self.configured(max_open_tasks=1)
        first = self.task()
        second = self.task(title="Other")
        with self.assertRaisesRegex(m.Fault, "OPEN_TASK_LIMIT"):
            hub.dispatch(first["id"], "cli")
        self.hub.cancel(second["id"], "No work started")
        hub.dispatch(first["id"], "cli")
        self.assertEqual(self.wait_done(hub, first["id"])["status"], "submitted")


class PolicyProtocolTests(unittest.TestCase):
    def setUp(self):
        import test_protocol as protocol
        protocol.ProtocolTests.setUp(self)
        self.policy_path = Path(self.tmp.name) / "policy.json"
        self.policy_path.write_text('{"version":1,"mode":"auto"}')
        self.policy_path.chmod(0o600)
        self.cmd += ["--policy", str(self.policy_path)]

    def test_doctor_loads_policy_without_creating_tasks_or_invoking_providers(self):
        result = subprocess.run(self.cmd + ["doctor"], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        value = json.loads(result.stdout)
        self.assertEqual(value["hub"]["collaboration_policy"]["mode"], "auto")
        self.assertFalse(value["provider_connections_tested"])
        hub = m.Hub(self.project, self.state, "claude")
        self.assertEqual(hub.list_tasks(), [])

    def test_stdio_status_resource_and_tool_denial_share_the_effective_policy(self):
        import test_protocol as protocol
        frames = protocol.ProtocolTests.init(self) + [
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "hub_status"}},
            {"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": "peercall://project"}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "task_create", "arguments": {
                "target": "codex", "title": "Edit", "instruction": "Change src", "mode": "edit", "scopes": ["src"]}}}]
        replies = protocol.ProtocolTests.run_frames(self, frames)
        self.assertEqual(len(replies[1]["result"]["tools"]), 14)
        status = replies[2]["result"]["structuredContent"]["collaboration_policy"]
        resource = json.loads(replies[3]["result"]["contents"][0]["text"])["collaboration_policy"]
        self.assertEqual(status["mode"], "auto")
        self.assertEqual(status, resource)
        self.assertTrue(replies[4]["result"]["isError"])
        self.assertIn("POLICY_DENIED", replies[4]["result"]["structuredContent"]["error"])

    def test_generated_three_clients_retain_policy_and_produce_private_rule_artifacts(self):
        output = Path(self.tmp.name) / "generated"
        result = subprocess.run(self.cmd + ["config", "--output", str(output)], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.state.exists(), "Generating configs must not initialize task state")
        import tomllib
        servers = {}
        for client in ("claude", "antigravity"):
            servers[client] = json.loads((output / (client + ".json")).read_text())["mcpServers"]["peercall"]
        servers["codex"] = tomllib.loads((output / "codex.toml").read_text())["mcp_servers"]["peercall"]
        for client, server in servers.items():
            with self.subTest(client=client):
                command = [server["command"], *server["args"][:-1], "call", "hub_status", "{}"]
                called = subprocess.run(command, capture_output=True, text=True, timeout=10)
                self.assertEqual(called.returncode, 0, called.stderr)
                hub = json.loads(called.stdout)
                self.assertEqual(hub["controller"], client)
                self.assertEqual(hub["collaboration_policy"]["mode"], "auto")
                self.assertNotIn(client, hub["collaboration_policy"]["allowed_targets"])
        for name in ("peercall-rules.md", "INSTALL-COLLABORATION.md"):
            path = output / name
            self.assertTrue(path.is_file())
            self.assertTrue(path.read_text().strip())
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        rules = output / "peercall-rules.md"
        rules.write_text("Existing operator instructions")
        repeated = subprocess.run(self.cmd + ["config", "--output", str(output)], capture_output=True, text=True, timeout=10)
        self.assertNotEqual(repeated.returncode, 0)
        self.assertEqual(rules.read_text(), "Existing operator instructions")

    def test_rule_collision_prevents_partial_config_generation(self):
        output = Path(self.tmp.name) / "collision"
        output.mkdir()
        (output / "peercall-rules.md").write_text("Keep this")
        result = subprocess.run(self.cmd + ["config", "--output", str(output)], capture_output=True, text=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("CONFIG_EXISTS", result.stderr)
        self.assertFalse((output / "claude.json").exists())
        self.assertEqual((output / "peercall-rules.md").read_text(), "Keep this")

    def test_bad_policy_cli_reports_config_error_before_initializing_state(self):
        self.policy_path.write_text('{"version":1,"mode":"auto","allowed_modes":["edit"]}')
        result = subprocess.run(self.cmd + ["doctor"], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 1)
        self.assertIn("INVALID_POLICY", result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertFalse(self.state.exists())


if __name__ == "__main__":
    unittest.main()
