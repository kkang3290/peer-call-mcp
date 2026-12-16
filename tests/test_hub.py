"""Real SQLite / multi-process tests. Each test names a broken contract."""
import concurrent.futures
import os
import time
import threading
from unittest.mock import patch
import importlib.util
import pathlib
import sqlite3
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("peer_call_mcp", ROOT / "peer_call_mcp.py")
m = importlib.util.module_from_spec(SPEC)
if SPEC.loader and (ROOT / "peer_call_mcp.py").exists():
    SPEC.loader.exec_module(m)


class HubTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.project = self.root / "project"
        self.project.mkdir()
        self.state = self.root / "state"
        self.assertTrue(hasattr(m, "Hub"), "Missing shared collaboration Hub")
        self.hub = m.Hub(self.project, self.state, "claude")

    def peer(self, name):
        return m.Hub(self.project, self.state, name)

    def task(self, **kw):
        args = dict(target="codex", title="Audit API", instruction="Inspect API contracts",
                    mode="review", acceptance=["Report concrete failures"])
        args.update(kw)
        return self.hub.create(**args)

    def submit(self, peer, task, **kw):
        claim = peer.claim(task["id"])
        return peer.submit(task["id"], claim["lease_token"], summary="Checked API",
                           changed_paths=[], checks=[{"command": "manual inspection", "outcome": "passed"}],
                           risks=[], **kw)

    def test_shared_state_survives_restart_and_is_project_bound(self):
        task = self.task()
        restarted = self.peer("antigravity")
        self.assertEqual(restarted.get(task["id"])["instruction"], "Inspect API contracts")
        self.assertEqual(self.peer("codex").inbox()[0]["id"], task["id"])
        other = self.root / "other"
        other.mkdir()
        with self.assertRaisesRegex(m.Fault, "PROJECT_MISMATCH"):
            m.Hub(other, self.state, "codex")

    def test_startup_tolerates_sqlite_removing_last_connection_sidecar(self):
        sidecar = self.state.resolve() / "hub.sqlite3-shm"
        sidecar.touch(mode=0o600)
        exists = pathlib.Path.exists
        def disappearing(path):
            present = exists(path)
            if present and path == sidecar:
                path.unlink()
            return present
        with patch.object(pathlib.Path, "exists", disappearing):
            try:
                peer = self.peer("codex")
            except FileNotFoundError:
                self.fail("SQLite removed a transient sidecar during startup")
        self.assertEqual(peer.list_tasks(), [])

    def test_startup_retries_busy_wal_transition_on_fresh_state(self):
        connect = sqlite3.connect
        class FirstWriterBusy(sqlite3.Connection):
            busy = True
            def execute(self, sql, *args):
                if sql.upper() == "PRAGMA JOURNAL_MODE=WAL" and FirstWriterBusy.busy:
                    FirstWriterBusy.busy = False
                    error = sqlite3.OperationalError("database is locked")
                    error.sqlite_errorcode = sqlite3.SQLITE_BUSY
                    raise error
                return super().execute(sql, *args)
        def competing_startup(*args, **kwargs):
            return connect(*args, **kwargs, factory=FirstWriterBusy)
        with patch.object(sqlite3, "connect", competing_startup):
            try:
                hub = m.Hub(self.project, self.root / "fresh", "codex")
            except sqlite3.OperationalError as exc:
                self.fail(f"Transient WAL contention prevented startup: {exc}")
        with hub.connect() as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")

    def test_decision_requires_the_attempt_that_was_reviewed(self):
        task = self.task()
        self.submit(self.peer("codex"), task)
        args = dict(task_id=task["id"], decision="accept", reason="Reviewed")
        with self.assertRaisesRegex(m.Fault, "INVALID_INPUT"):
            self.hub.call("task_decide", args)
        self.assertEqual(self.hub.get(task["id"])["status"], "submitted")

    def test_stale_window_cannot_accept_or_reject_a_different_receipt(self):
        task = self.task()
        self.submit(self.peer("codex"), task)
        reviewed = self.hub.get(task["id"])
        other = self.peer("claude")
        other.decide(task["id"], "reject", "One more check", expected_attempt=1)
        other.followup(task["id"], "Inspect retries")
        self.submit(self.peer("codex"), task)
        for decision in ("accept", "reject"):
            with self.assertRaisesRegex(m.Fault, "STALE_ATTEMPT"):
                self.hub.call("task_decide", dict(task_id=task["id"], decision=decision,
                              reason="First round", expected_attempt=reviewed["attempt"]))
        self.assertEqual(self.hub.get(task["id"])["status"], "submitted")

    def test_only_assignee_can_claim_and_only_requester_can_accept(self):
        task = self.task()
        with self.assertRaisesRegex(m.Fault, "FORBIDDEN"):
            self.peer("antigravity").claim(task["id"])
        self.submit(self.peer("codex"), task)
        self.assertEqual(self.hub.get(task["id"])["status"], "submitted")
        with self.assertRaisesRegex(m.Fault, "FORBIDDEN"):
            self.peer("codex").decide(task["id"], "accept", "Looks fine", expected_attempt=1)
        self.assertEqual(self.hub.decide(task["id"], "accept", "Verified locally", expected_attempt=1)["status"], "accepted")

    def test_claim_is_atomic_across_connections(self):
        task = self.task()
        def claim(_):
            try:
                self.peer("codex").claim(task["id"])
                return "claimed"
            except m.Fault:
                return "refused"
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            outcomes = list(pool.map(claim, range(6)))
        self.assertEqual(outcomes.count("claimed"), 1)
        self.assertNotIn("lease_token", self.hub.get(task["id"]))

    def test_expired_lease_fences_late_results_without_replaying_task(self):
        task = self.task()
        peer = self.peer("codex")
        claim = peer.claim(task["id"], lease_seconds=30)
        with self.hub.connect() as db:
            db.execute("UPDATE tasks SET data=json_set(data,'$.lease_until',0) WHERE id=?", (task["id"],))
        self.assertEqual(self.hub.get(task["id"])["status"], "interrupted")
        with self.assertRaisesRegex(m.Fault, "LEASE"):
            peer.heartbeat(task["id"], claim["lease_token"])
        with self.assertRaises(m.Fault):
            peer.claim(task["id"])

    def test_edit_scopes_block_overlapping_writers_but_allow_disjoint_work(self):
        self.task(target="codex", mode="edit", scopes=["src/api"])
        with self.assertRaisesRegex(m.Fault, "SCOPE_CONFLICT"):
            self.task(target="antigravity", mode="edit", scopes=["src/api/auth.py"])
        second = self.task(target="antigravity", mode="edit", scopes=["src/ui"])
        self.assertEqual(second["target"], "antigravity")
        self.assertEqual(self.task(mode="review")["mode"], "review")

    def test_scope_case_matches_volume_for_existing_and_future_files(self):
        src = self.project / "Src"
        src.mkdir()
        (src / "App.py").touch()
        insensitive = (self.project / "src" / "app.py").exists()
        for first, second in (("Src/App.py", "src/app.py"), ("Future", "future/new.py")):
            with self.subTest(first=first):
                self.task(mode="edit", scopes=[first])
                if insensitive:
                    with self.assertRaisesRegex(m.Fault, "SCOPE_CONFLICT"):
                        self.task(mode="edit", scopes=[second])
                else:
                    self.task(mode="edit", scopes=[second])

    def test_receipt_uses_volume_case_rules_for_scope_membership(self):
        (self.project / "Src").mkdir()
        task = self.task(mode="edit", scopes=["Src"])
        peer = self.peer("codex")
        token = peer.claim(task["id"])["lease_token"]
        def submit():
            return peer.submit(task["id"], token, "Edited", ["src/a.py"], [], [])
        if (self.project / "src").exists():
            try:
                self.assertEqual(submit()["status"], "submitted")
            except m.Fault as exc:
                self.fail(str(exc))
        else:
            with self.assertRaisesRegex(m.Fault, "OUT_OF_SCOPE"):
                submit()

    def test_path_traversal_absolute_and_symlink_escapes_are_rejected(self):
        (self.project / "escape").symlink_to(self.root, target_is_directory=True)
        for path in ["../secret", str(self.root), "escape/private", ".git/config", ".peercall/x"]:
            with self.subTest(path=path), self.assertRaises(m.Fault):
                self.task(mode="edit", scopes=[path])
        with self.assertRaises(m.Fault):
            self.task(mode="edit", scopes=[])

    def test_receipt_cannot_claim_out_of_scope_or_readonly_changes(self):
        task = self.task()
        peer = self.peer("codex")
        claim = peer.claim(task["id"])
        with self.assertRaisesRegex(m.Fault, "READ_ONLY"):
            peer.submit(task["id"], claim["lease_token"], "oops", ["api.py"], [], [])
        self.hub.cancel(task["id"], "Replace task")
        edit = self.task(mode="edit", scopes=["src/api"])
        claim = peer.claim(edit["id"])
        with self.assertRaisesRegex(m.Fault, "OUT_OF_SCOPE"):
            peer.submit(edit["id"], claim["lease_token"], "oops", ["src/ui/a.ts"], [], [])

    def test_same_idempotency_key_never_duplicates_and_conflicting_payload_refuses(self):
        first = self.task(idempotency_key="order-001")
        self.assertEqual(self.task(idempotency_key="order-001")["id"], first["id"])
        with self.assertRaisesRegex(m.Fault, "IDEMPOTENCY_CONFLICT"):
            self.task(idempotency_key="order-001", title="Different")

    def test_followup_keeps_history_and_stops_review_after_two_rejections(self):
        task = self.task()
        for round_no in (1, 2):
            self.submit(self.peer("codex"), task)
            self.hub.decide(task["id"], "reject", "Still unsafe", expected_attempt=round_no)
            if round_no == 1:
                task = self.hub.followup(task["id"], "Check retry safety")
                self.assertEqual(task["status"], "queued")
        with self.assertRaisesRegex(m.Fault, "REVIEW_LIMIT"):
            self.hub.followup(task["id"], "Try again")
        history = self.hub.get(task["id"])["history"]
        self.assertEqual(sum(e["kind"] == "submitted" for e in history), 2)

    def test_parent_requires_running_assignee_and_limits_delegation_depth(self):
        parent = self.task()
        with self.assertRaises(m.Fault):
            self.peer("antigravity").create("claude", "bad", "bad", parent_id=parent["id"])
        parent_claim = self.peer("codex").claim(parent["id"])
        child = self.peer("codex").create("antigravity", "Inspect UI", "Inspect UI", parent_id=parent["id"])
        self.peer("antigravity").claim(child["id"])
        with self.assertRaisesRegex(m.Fault, "DEPTH_LIMIT"):
            self.peer("antigravity").create("claude", "nested", "nested", parent_id=child["id"])
        with self.assertRaisesRegex(m.Fault, "CHILD_ACTIVE"):
            self.peer("codex").submit(parent["id"], parent_claim["lease_token"], "done", [], [], [])

    def test_only_manual_peer_parents_allow_children(self):
        peer = self.peer("codex")
        for transport in ("cli", "codex_desktop"):
            with self.subTest(transport=transport):
                parent = self.task()
                with peer.connect(write=True) as db:
                    peer._claim(db, peer._load(db, parent["id"]), 90, transport)
                with self.assertRaisesRegex(m.Fault, "PARENT_INACTIVE"):
                    peer.create("antigravity", "Review", "Check", parent_id=parent["id"])

    def test_child_cannot_reopen_after_parent_submit_close_or_new_attempt(self):
        peer = self.peer("codex")
        for status in ("submitted", "cancelled", "accepted", "new_attempt"):
            with self.subTest(status=status):
                parent = self.task()
                claim = peer.claim(parent["id"])
                child = peer.create("antigravity", "Inspect", "Read", parent_id=parent["id"])
                self.submit(self.peer("antigravity"), child)
                peer.decide(child["id"], "accept", "Checked", expected_attempt=1)
                if status == "cancelled":
                    self.hub.cancel(parent["id"], "Stop")
                else:
                    peer.submit(parent["id"], claim["lease_token"], "Done", [], [], [])
                    if status != "submitted":
                        self.hub.decide(parent["id"], "accept", "Done", expected_attempt=1)
                    if status == "new_attempt":
                        self.hub.followup(parent["id"], "New scope of review")
                        peer.claim(parent["id"])
                with self.assertRaisesRegex(m.Fault, "PARENT_INACTIVE"):
                    peer.followup(child["id"], "More work")
                self.assertEqual(peer.get(child["id"])["status"], "accepted")

    def test_messages_are_durable_and_cancel_fences_submission(self):
        task = self.task()
        peer = self.peer("codex")
        claim = peer.claim(task["id"])
        self.hub.message(task["id"], "Need screenshot")
        self.assertEqual(peer.get(task["id"])["history"][-1]["body"], "Need screenshot")
        self.hub.cancel(task["id"], "User stopped")
        with self.assertRaises(m.Fault):
            peer.submit(task["id"], claim["lease_token"], "late", [], [], [])

    def test_input_types_limits_and_unknown_fields_are_checked_before_mutation(self):
        for args in [{"target": "evil", "title": "x", "instruction": "x"},
                     {"target": "codex", "title": "", "instruction": "x"},
                     {"target": "codex", "title": "x", "instruction": "x", "surprise": 1},
                     {"target": "codex", "title": "x", "instruction": "x", "scopes": "src"}]:
            with self.subTest(args=args), self.assertRaises(m.Fault):
                self.hub.call("task_create", args)
        self.assertEqual(self.hub.list_tasks(), [])

    def test_symlink_aliases_cannot_bypass_writable_scope_conflicts(self):
        (self.project / "src").mkdir()
        (self.project / "alias").symlink_to(self.project / "src", target_is_directory=True)
        self.task(mode="edit", scopes=["alias/api"])
        with self.assertRaisesRegex(m.Fault, "SCOPE_CONFLICT"):
            self.task(target="antigravity", mode="edit", scopes=["src/api/auth.py"])

    def test_original_instruction_remains_in_audit_history_after_followup(self):
        task = self.task()
        self.submit(self.peer("codex"), task)
        self.hub.decide(task["id"], "reject", "Check retry path", expected_attempt=1)
        self.hub.followup(task["id"], "Now focus on retries")
        history = self.hub.get(task["id"])["history"]
        self.assertEqual(history[0]["body"].get("instruction"), "Inspect API contracts")

    def test_controller_cannot_delegate_to_itself(self):
        with self.assertRaisesRegex(m.Fault, "INVALID_INPUT"):
            self.task(target="claude")
        self.assertEqual(self.hub.list_tasks(), [])

    def test_automatic_worker_cannot_create_new_delegations(self):
        with patch.dict(os.environ, {"PEERCALL_WORKER": "1"}):
            with self.assertRaisesRegex(m.Fault, "DEPTH_LIMIT"):
                self.task()
        self.assertEqual(self.hub.list_tasks(), [])

    def test_task_result_waits_for_real_receipt_and_does_not_accept_it(self):
        task = self.task()
        peer = self.peer("codex")
        claim = peer.claim(task["id"])
        def complete():
            time.sleep(0.08)
            peer.submit(task["id"], claim["lease_token"], "Waited receipt", [], [], [])
        thread = threading.Thread(target=complete)
        thread.start()
        self.addCleanup(thread.join)
        result = self.hub.call("task_result", {"task_id": task["id"], "wait_seconds": 1})
        self.assertEqual(result["status"], "submitted")
        self.assertEqual(result["receipt"]["summary"], "Waited receipt")
        self.assertNotIn("lease_token", result)

    def test_task_result_timeout_returns_running_without_replay(self):
        task = self.task()
        self.peer("codex").claim(task["id"])
        started = time.monotonic()
        result = self.hub.call("task_result", {"task_id": task["id"], "wait_seconds": 1})
        self.assertEqual(result["status"], "running")
        self.assertGreaterEqual(time.monotonic() - started, 0.9)
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(len(self.hub.list_tasks()), 1)
        with self.assertRaises(m.Fault):
            self.hub.call("task_result", {"task_id": task["id"], "wait_seconds": 31})

    def test_state_permissions_are_private(self):
        self.task()
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.state / "hub.sqlite3").stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
