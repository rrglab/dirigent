# Agent entry point — dirigent

`dirigent/` implements local SQLite orchestration, checkpoint recovery, and a dispatch outbox; `examples/demo.py` uses a trusted synthetic worker. Read [README.md](README.md) for project scope.

## Verify locally

Use Python 3.11+ from a clean checkout. Run only the fixture commands below; report the exact revision, results and any skips.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
python -m unittest discover -s tests -v
python examples/demo.py
dirigent --help
```

## Boundaries

Run local trusted workers only, in a dedicated workspace. An interrupted dispatch may have occurred and must be reconciled. Context rollback does not undo filesystem or external effects; there is no execution sandbox.
