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
        requester.decide(task["id"], "reject", "Check another case", expected_attempt=done["attempt"])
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

    def test_cli_receipt_without_session_cannot_silently_start_a_new_conversation(self):
        hub = self.configured(provider="missing_session")
        task = self.task()
        hub.dispatch(task["id"], "cli")
        done = self.wait_status(hub, task["id"])
        self.assertEqual(done["status"], "failed")
        self.assertIn("SESSION_MISSING", done["error"])
        self.assertNotIn("receipt", done)

    def test_legacy_cli_receipt_without_session_does_not_launch_followup(self):
        hub = self.configured()
        task = self.task()
        peer = self.claim_worker(hub, task, "cli")
        with peer.connect() as db:
            token = peer._load(db, task["id"])["lease_token"]
        peer.submit(task["id"], token, "Legacy receipt", [], [], [])
        hub.decide(task["id"], "accept", "Verified", expected_attempt=1)
        hub.followup(task["id"], "More work")
        with self.assertRaisesRegex(m.Fault, "SESSION_MISSING"):
            hub.dispatch(task["id"], "cli")
        self.assertEqual(hub.get(task["id"])["status"], "queued")

    def test_resumed_cli_cannot_replace_original_session(self):
        hub = self.configured(provider="changed_session")
        task = self.task()
        hub.dispatch(task["id"], "cli")
        first = self.wait_status(hub, task["id"])
        self.assertEqual(first["status"], "submitted", first)
        hub.decide(task["id"], "reject", "Check more", expected_attempt=first["attempt"])
        hub.followup(task["id"], "Audit retries")
        hub.dispatch(task["id"], "cli")
        done = self.wait_status(hub, task["id"])
        self.assertEqual(done["status"], "failed")
        self.assertIn("SESSION_MISMATCH", done["error"])
        self.assertEqual(done["session_id"], first["session_id"])
        self.assertNotIn("receipt", done)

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
        hub.decide(task["id"], "reject", "Check retry path", expected_attempt=first["attempt"])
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

    @unittest.skipUnless(os.name == "posix", "Process group cleanup uses POSIX sessions")
    def test_timeout_after_group_leader_exits_does_not_wait_for_inherited_pipe(self):
        # The group leader exits immediately. Its child keeps stdout open.
        child = "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(5)"
        provider = ("import subprocess,sys; sys.stdin.read(); "
                    "subprocess.Popen([sys.executable, '-I', '-c', sys.argv[1]])")
        hub = self.configured(command=[sys.executable, "-I", "-c", provider, child], timeout_seconds=1)
        task = self.task()
        started = time.monotonic()
        hub.dispatch(task["id"], "cli")
        done = self.wait_status(hub, task["id"])
        self.assertEqual(done["status"], "failed")
        self.assertIn("TIMEOUT", done["error"])
        self.assertLess(time.monotonic() - started, 3)

    def claim_worker(self, hub, task, transport):
        # Run the real worker synchronously so cancellation can be interleaved precisely.
        peer = m.Hub(self.project, self.state, task["target"], hub.adapters)
        with peer.connect(write=True) as db:
            peer._claim(db, peer._load(db, task["id"]), 90, transport)
        return peer

    def test_cancel_during_prompt_preparation_prevents_cli_launch(self):
        hub = self.configured()
        task = self.task()
        peer = self.claim_worker(hub, task, "cli")
        prepare = m.worker_prompt
        def cancel_after_prepare(*args):
            prompt = prepare(*args)
            hub.cancel(task["id"], "Stop before launch")
            return prompt
        with patch.object(m, "worker_prompt", cancel_after_prepare), \
                patch.object(m.subprocess, "Popen", wraps=m.subprocess.Popen) as launches:
            m.run_worker(peer, task["id"], 1)
        self.assertEqual(hub.get(task["id"])["status"], "cancelled")
        self.assertEqual(launches.call_count, 0)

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

    def test_cancel_after_bridge_preflight_prevents_new_and_resume_delivery(self):
        for resume in (False, True):
            with self.subTest(resume=resume):
                hub = self.desktop()
                task = self.task()
                if resume:
                    hub.dispatch(task["id"], "codex_desktop")
                    first = self.wait_status(hub, task["id"])
                    hub.decide(task["id"], "accept", "Verified", expected_attempt=first["attempt"])
                    task = hub.followup(task["id"], "One more check")
                self.log.write_text("")
                peer = self.claim_worker(hub, task, "codex_desktop")
                call = m.StdioPeer.call
                def preflight(bridge, name, arguments):
                    result = call(bridge, name, arguments)
                    if name == ("codex_result" if resume else "codex_threads"):
                        hub.cancel(task["id"], "Stop before send")
                    return result
                with patch.object(m.StdioPeer, "call", preflight):
                    m.run_worker(peer, task["id"], task["attempt"])
                self.assertEqual(hub.get(task["id"])["status"], "cancelled")
                calls = [json.loads(line)["tool"] for line in self.log.read_text().splitlines()]
                self.assertNotIn("codex_new", calls)
                self.assertNotIn("codex_send", calls)

    def test_desktop_resume_rejects_an_unexpected_thread_before_polling(self):
        hub = self.desktop("wrong_thread")
        task = self.task()
        hub.dispatch(task["id"], "codex_desktop")
        first = self.wait_status(hub, task["id"])
        hub.decide(task["id"], "accept", "Verified", expected_attempt=first["attempt"])
        hub.followup(task["id"], "One more check")
        hub.dispatch(task["id"], "codex_desktop")
        done = self.wait_status(hub, task["id"])
        self.assertEqual(done["status"], "interrupted")
        self.assertIn("SESSION_MISMATCH", done["error"])
        self.assertEqual(done["session_id"], first["session_id"])
        self.assertNotIn("receipt", done)
        self.assertEqual(json.loads(self.log.read_text().splitlines()[-1])["tool"], "codex_send")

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
