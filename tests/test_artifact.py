import hashlib
import tempfile
import unittest
from pathlib import Path

from dirigent.adapters import ArtifactVerifier
from dirigent.core import Engine, Store


class TestArtifact(unittest.TestCase):
    def test_agent_claim_cannot_replace_real_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root / "db.sqlite")
            try:
                acceptance = {"artifact": "result.txt", "sha256": hashlib.sha256(b"correct").hexdigest()}
                mission = store.create("produce file", acceptance)
                engine = Engine("a", frozenset(), "m", "e")
                attempt = store.claim(mission, [engine])
                store.start(attempt)
                (root / "result.txt").write_bytes(b"wrong")
                store.submit(attempt, {"passed": True})
                self.assertFalse(store.verify(mission, ArtifactVerifier(root)))
                store.authorize_retry(mission, "test fixture no outstanding effects")
                attempt = store.claim(mission, [engine])
                store.start(attempt)
                (root / "result.txt").write_bytes(b"correct")
                store.submit(attempt, {"passed": False})
                self.assertTrue(store.verify(mission, ArtifactVerifier(root)))
            finally:
                store.close()
