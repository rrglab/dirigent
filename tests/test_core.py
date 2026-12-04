import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from dirigent.adapters import ExactVerifier, JsonProcess
from dirigent.core import Conflict, Engine, Store, run


class TestDirigent(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.path = self.root / "db.sqlite"
        self.store = Store(self.path)
        self.a = Engine("a", frozenset({"code"}), "model-a", "host-a", 1)
        self.b = Engine("b", frozenset({"code"}), "model-b", "host-b", 2)
        self.verifier = ExactVerifier()

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def mission(self, parent=None):
        return self.store.create("produce result", {"equals": {"answer": 42}}, ["code"], parent=parent)

    def worker(self, name, script):
        path = self.root / name
        path.write_text(script)
        return JsonProcess([sys.executable, str(path)], self.root, trusted_local=True)

    def good(self):
        return self.worker("good.py", "import json,sys\nr=json.load(sys.stdin)\nprint(json.dumps({'answer':42}))")

    def test_real_process_and_independent_acceptance(self):
        mission = self.mission()
        run(self.store, mission, [self.a], {"a": self.good()})
        self.assertEqual(self.store.get(mission)["state"], "verifying")
        self.assertTrue(self.store.verify(mission, self.verifier))
        self.assertEqual(self.store.get(mission)["state"], "completed")

    def test_restart_switch_after_actual_process_death(self):
        mission = self.mission()
        cp = self.store.checkpoint(mission, {"partial": 41})
        bad = self.worker("bad.py", "import os,signal\nos.kill(os.getpid(),signal.SIGKILL)")
        with self.assertRaises(RuntimeError):
            run(self.store, mission, [self.a], {"a": bad})
        self.store.close()
        self.store = Store(self.path)
        self.assertEqual(self.store.get(mission)["state"], "uncertain")
        with self.assertRaises(Conflict):
            self.store.claim(mission, [self.b])
        self.store.authorize_retry(mission, "test fixture process exited; no external effects")
        self.store.restore(mission, cp)
        good = self.worker("resume.py", "import json,sys\nr=json.load(sys.stdin)\nassert r['model']=='model-b'\nassert r['environment']=='host-b'\nprint(json.dumps({'answer':r['context']['partial']+1}))")
        run(self.store, mission, [self.b], {"b": good})
        self.assertTrue(self.store.verify(mission, self.verifier))
        claims = [e["payload"] for e in self.store.events(mission) if e["kind"] == "claimed"]
        self.assertEqual([x["engine"] for x in claims], ["a", "b"])

    def test_durable_outbox_and_stale_fencing(self):
        mission = self.mission()
        old = self.store.claim(mission, [self.b, self.a])
        self.assertEqual(old.engine.id, "a")
        self.store.close()
        self.store = Store(self.path)
        self.assertEqual(self.store.pending()[0]["token"], old.token)
        self.assertEqual(self.store.recover(mission, old.token, "unstarted"), "ready")
        new = self.store.claim(mission, [self.b])
        with self.assertRaises(Conflict):
            self.store.start(old)
        with self.assertRaises(Conflict):
            self.store.checkpoint(mission, {"bad": True}, old.token)
        self.store.start(new)
        with self.assertRaises(Conflict):
            self.store.start(new)
        with self.assertRaises(Conflict):
            self.store.submit(old, {"answer": 42})
        self.store.submit(new, {"answer": 42})
        self.assertTrue(self.store.verify(mission, self.verifier))

    def test_concurrent_claim(self):
        mission = self.mission()
        other = Store(self.path)
        try:
            self.store.claim(mission, [self.a])
            with self.assertRaises(Conflict):
                other.claim(mission, [self.b])
        finally:
            other.close()

    def test_capability_filter(self):
        mission = self.mission()
        cheap = Engine("cheap", frozenset(), "m", "e", 0)
        with self.assertRaises(Conflict):
            self.store.claim(mission, [cheap])
        self.assertEqual(self.store.claim(mission, [cheap, self.b]).engine.id, "b")

    def test_false_success_rejected(self):
        mission = self.mission()
        worker = self.worker("liar.py", "print('{\"passed\":true,\"answer\":0}')")
        run(self.store, mission, [self.a], {"a": worker})
        self.assertFalse(self.store.verify(mission, self.verifier))
        self.assertEqual(self.store.get(mission)["state"], "rejected")

    def test_delegation_gate(self):
        parent = self.mission()
        child = self.mission(parent)
        run(self.store, parent, [self.a], {"a": self.good()})
        with self.assertRaises(Conflict):
            self.store.verify(parent, self.verifier)
        run(self.store, child, [self.b], {"b": self.good()})
        self.assertTrue(self.store.verify(child, self.verifier))
        self.assertTrue(self.store.verify(parent, self.verifier))

    def test_local_trust_explicit(self):
        with self.assertRaises(ValueError):
            JsonProcess(["echo"], self.root)

    def test_restore_only_own_checkpoint(self):
        a, b = self.mission(), self.mission()
        cp = self.store.checkpoint(a, {"partial": 2})
        with self.assertRaises(KeyError):
            self.store.restore(b, cp)
        self.store.checkpoint(a, {"partial": 3})
        self.store.restore(a, cp)
        self.assertEqual(self.store.get(a)["context"], {"partial": 2})

    def test_cli_separate_processes(self):
        def call(*args):
            return json.loads(subprocess.check_output(
                [sys.executable, "-m", "dirigent.cli", "--db", str(self.path), *args]))
        mid = call("create", "produce", '{"equals":{"answer":42}}')["id"]
        worker = self.good()
        call("run", mid, "--engine", "a", "--model", "m", "--environment", "local",
             "--cwd", str(self.root), "--trusted-local", *worker.argv)
        self.assertTrue(call("verify", mid)["passed"])
        self.assertEqual(call("status", mid)["state"], "completed")


if __name__ == "__main__":
    unittest.main()
