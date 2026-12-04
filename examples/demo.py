import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from dirigent.core import Store, Engine, run
from dirigent.adapters import ExactVerifier, JsonProcess
with TemporaryDirectory() as td:
    store=Store(Path(td)/"mission.sqlite")
    try:
        mid=store.create("Produce synthetic result", {"equals":{"answer":42}})
        engine=Engine("demo",frozenset(),"none","local")
        worker=JsonProcess([sys.executable,"-c","import json,sys; json.load(sys.stdin); print(json.dumps({'answer':42}))"],td,trusted_local=True)
        run(store,mid,[engine],{"demo":worker})
        assert store.verify(mid,ExactVerifier())
        print("PASS: verified synthetic mission")
    finally:
        store.close()
