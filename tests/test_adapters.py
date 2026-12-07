"""Adapters run real controlled subprocesses; no actual models or GUI are started."""
import os
from unittest.mock import patch
import json
import sys
import time
import unittest
import test_hub as support
from test_hub import m, ROOT


class AdapterTests(unittest.TestCase):
    peer = support.HubTests.peer
    task = support.HubTests.task

    def setUp(self):
        support.HubTests.setUp(self)
        self.config = self.root / "adapters.json"
        self.log = self.root / "bridge.jsonl"

    def configured(self, target="codex", provider=None, **overrides):
        self.assertTrue(hasattr(m.Hub, "dispatch"), "Missing explicit opt-in adapter dispatch")
        entry = dict(enabled=True, command=[sys.executable, "-I", str(ROOT / "tests/fake_provider.py"), provider or target],
                     timeout_seconds=10, allow_edit=False)
        entry.update(overrides)
        self.config.write_text(json.dumps({target: entry}))
        return m.Hub(self.project, self.state, "claude", adapters=self.config)

    def wait_status(self, hub, task_id, statuses=("submitted", "failed", "interrupted", "cancelled")):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            task = hub.get(task_id)
            if task["status"] in statuses:
                return task
            time.sleep(0.03)
        self.fail("Worker failed to reach terminal status")

    def test_explicit_claude_worker_can_launch_from_a_claude_host(self):
        self.configured("claude")
        requester = m.Hub(self.project, self.state, "codex", adapters=self.config)
        task = requester.create("claude", "Audit", "Audit API")
        with patch.dict(os.environ, {"CLAUDECODE": "1"}):
            requester.dispatch(task["id"], "cli")
        done = self.wait_status(requester, task["id"])
        self.assertEqual(done["status"], "submitted", done)

    def test_opt_in_edit_uses_edit_permissions_without_bypassing_all_permissions(self):
        command = m.cli_command({"command": ["/example/claude"]}, {"target": "claude", "mode": "edit"})
        self.assertEqual(command[command.index("--permission-mode") + 1], "acceptEdits")
        self.assertNotIn("--dangerously-skip-permissions", command)

    def test_status_reports_configured_transports_without_calling_provider(self):
        hub = self.configured()
        self.assertTrue(hub.status()["transports"].get("cli", {}).get("codex"), "Configured transport is invisible")
        self.assertFalse(hub.status()["transports"]["cli"]["claude"])

    def test_dispatch_requires_operator_opt_in_before_state_change(self):
        self.assertTrue(hasattr(m.Hub, "dispatch"), "Missing explicit opt-in adapter dispatch")
        task = self.task()
        with self.assertRaisesRegex(m.Fault, "DISABLED"):
            self.hub.dispatch(task["id"], "cli")
        self.assertEqual(self.hub.get(task["id"])["status"], "queued")

    def test_cli_worker_returns_receipt_session_and_followup_uses_same_session(self):
        hub = self.configured("claude")
        # Requester is Codex so that Claude is the genuine assignee.
        requester = m.Hub(self.project, self.state, "codex", adapters=self.config)
        task = requester.create("claude", "Audit", "Audit API")
        requester.dispatch(task["id"], "cli")
        done = self.wait_status(hub, task["id"])
        self.assertEqual(done["status"], "submitted", done)
        self.assertEqual(done["receipt"]["summary"], "API audited")
        self.assertEqual(done["session_id"], "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee")
        requester.decide(task["id"], "reject", "Check another case")
        requester.followup(task["id"], "Audit retries")
        requester.dispatch(task["id"], "cli")
        self.assertEqual(self.wait_status(hub, task["id"])["status"], "submitted")

    def test_codex_cli_passes_sandbox_flags_and_receives_jsonl_final_answer(self):
        hub = self.configured()
        task = self.task()
        hub.dispatch(task["id"], "cli")
        done = self.wait_status(hub, task["id"])
        self.assertEqual(done["status"], "submitted", done)
        self.assertEqual(done["receipt"]["checks"][0]["outcome"], "passed")

    def test_edit_and_unconfigured_antigravity_cli_are_fail_closed(self):
        hub = self.configured()
        task = self.task(mode="edit", scopes=["src"])
        with self.assertRaisesRegex(m.Fault, "EDIT_DISABLED"):
            hub.dispatch(task["id"], "cli")
        other = self.task(target="antigravity")
        with self.assertRaisesRegex(m.Fault, "ADAPTER_DISABLED"):
            hub.dispatch(other["id"], "cli")
        self.assertEqual(hub.get(task["id"])["status"], "queued")

    def test_antigravity_cli_uses_native_ndjson_and_returns_receipt(self):
        hub = self.configured("antigravity")
        task = self.task(target="antigravity", title="Audit", instruction="Audit the API")
        hub.dispatch(task["id"], "cli")
        done = self.wait_status(hub, task["id"])
        self.assertEqual(done["status"], "submitted", done)
        self.assertEqual(done["receipt"]["summary"], "API audited")
        self.assertEqual(done["session_id"], "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee")
        self.assertTrue(hub.status()["transports"]["cli"]["antigravity"])

    def test_antigravity_followup_resumes_exact_provider_conversation(self):
        hub = self.configured("antigravity")
        task = self.task(target="antigravity", title="Audit", instruction="Audit API")
        hub.dispatch(task["id"], "cli")
        first = self.wait_status(hub, task["id"])
        self.assertEqual(first["status"], "submitted", first)
        hub.decide(task["id"], "reject", "Check retry path")
        hub.followup(task["id"], "Audit retries")
        hub.dispatch(task["id"], "cli")
        done = self.wait_status(hub, task["id"])
        self.assertEqual(done["status"], "submitted", done)
        self.assertEqual(done["session_id"], first["session_id"])
        self.assertEqual(done["receipt"]["summary"], "Same Antigravity conversation resumed")

    def test_antigravity_error_result_cannot_submit_even_with_success_exit_code(self):
        hub = self.configured("antigravity", "antigravity_error")
        task = self.task(target="antigravity", title="Audit", instruction="Audit API")
        hub.dispatch(task["id"], "cli")
        done = self.wait_status(hub, task["id"])
        self.assertEqual(done["status"], "failed", done)
        self.assertIn("PROVIDER_FAILED", done["error"])
        self.assertNotIn("receipt", done)

    def test_antigravity_edit_requires_separate_operator_permission(self):
        hub = self.configured("antigravity")
        task = self.task(target="antigravity", mode="edit", scopes=["src"])
        with self.assertRaisesRegex(m.Fault, "EDIT_DISABLED"):
            hub.dispatch(task["id"], "cli")
        self.assertEqual(hub.get(task["id"])["status"], "queued")

    def test_antigravity_permissions_and_timeout_map_to_native_flags(self):
        entry = {"command": ["/example/agy"], "timeout_seconds": 37}
        for mode, expected in [("plan", "plan"), ("review", "plan"), ("edit", "accept-edits")]:
            with self.subTest(mode=mode):
                command = m.cli_command(entry, {"target": "antigravity", "mode": mode})
                self.assertEqual(command[command.index("--mode") + 1], expected)
                self.assertEqual(command[command.index("--print-timeout") + 1], "37s")
                self.assertNotIn("--dangerously-skip-permissions", command)

    def test_antigravity_non_cli_transport_is_still_rejected(self):
        hub = self.configured("antigravity")
        task = self.task(target="antigravity")
        with self.assertRaisesRegex(m.Fault, "UNSUPPORTED"):
            hub.dispatch(task["id"], "codex_desktop")

    def test_invalid_output_exit_failure_and_overflow_never_mark_done(self):
        for provider in ("invalid", "crash", "overflow"):
            with self.subTest(provider=provider):
                hub = self.configured("claude", provider)
                requester = m.Hub(self.project, self.state, "codex", adapters=self.config)
                task = requester.create("claude", "Audit", "Audit API")
                requester.dispatch(task["id"], "cli")
                done = self.wait_status(hub, task["id"])
                self.assertEqual(done["status"], "failed", done)
                self.assertNotIn("receipt", done)

    def test_timeout_and_cancel_stop_only_owned_subprocess(self):
        hub = self.configured("codex", "slow", timeout_seconds=1)
        task = self.task()
        hub.dispatch(task["id"], "cli")
        self.assertEqual(self.wait_status(hub, task["id"])["status"], "failed")
        hub = self.configured("codex", "slow")
        task = self.task()
        hub.dispatch(task["id"], "cli")
        hub.cancel(task["id"], "User stopped")
        time.sleep(0.3)
        self.assertEqual(hub.get(task["id"])["status"], "cancelled")

    def desktop(self, provider="bridge"):
        self.assertTrue(hasattr(m.Hub, "dispatch"), "Missing opt-in desktop relay")
        command = [sys.executable, "-I", str(ROOT / "tests/fake_provider.py"), provider,
                   str(self.project.resolve()), str(self.log)]
        self.config.write_text(json.dumps({"codex_desktop": {
            "enabled": True, "command": command, "resolver_command": command, "timeout_seconds": 5,
            "allow_edit": False}}))
        return m.Hub(self.project, self.state, "claude", adapters=self.config)

    def test_desktop_checks_exact_project_and_keeps_new_and_poll_in_same_connection(self):
        hub = self.desktop()
        task = self.task()
        hub.dispatch(task["id"], "codex_desktop")
        done = self.wait_status(hub, task["id"])
        self.assertEqual(done["status"], "submitted", done)
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual([c["tool"] for c in calls], ["codex_resolve_project", "codex_threads", "codex_new", "codex_result"])
        self.assertEqual(calls[0]["args"]["directory"], str(self.project.resolve()))
        self.assertEqual(calls[2]["args"]["project"], "fixture-project")

    def test_desktop_stalled_reader_respects_deadline_during_large_send(self):
        hub = self.desktop("notreading")
        config = json.loads(self.config.read_text())
        config["codex_desktop"]["timeout_seconds"] = 1
        self.config.write_text(json.dumps(config))
        task = self.task(instruction="x" * 100_000)
        started = time.monotonic()
        hub.dispatch(task["id"], "codex_desktop")
        done = self.wait_status(hub, task["id"])
        self.assertIn(done["status"], ("failed", "interrupted"))
        self.assertLess(time.monotonic() - started, 3, "Bridge pipe write bypassed worker timeout")

    def test_desktop_mismatch_or_uncertain_send_does_not_retry_or_fallback(self):
        for provider, count in [("mismatch", 0), ("uncertain", 1)]:
            with self.subTest(provider=provider):
                if self.log.exists():
                    self.log.unlink()  # Test-owned fixture only.
                hub = self.desktop(provider)
                task = self.task()
                hub.dispatch(task["id"], "codex_desktop")
                done = self.wait_status(hub, task["id"])
                self.assertIn(done["status"], ("failed", "interrupted"))
                calls = [json.loads(line)["tool"] for line in self.log.read_text().splitlines()]
                self.assertEqual(calls.count("codex_new"), count)
                self.assertNotIn("codex_result", calls)


if __name__ == "__main__":
    unittest.main()
