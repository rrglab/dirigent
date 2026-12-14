# Dirigent

Durable local mission orchestration with transactional SQLite events and dispatch outbox, explicit acceptance contracts, checkpointing and recovery. The mission survives a process restart independently of the selected worker.

**Using an AI agent?** Start with [AGENTS.md](AGENTS.md) for the verification commands, source entry points and limits.

## Quick start

```sh
git clone https://github.com/rrglab/dirigent.git
cd dirigent
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
python -m unittest discover -s tests -v
python examples/demo.py
dirigent --help
```

Python 3.11+, Linux/Unix. No runtime dependencies. The demo runs a trusted synthetic JSON worker and verifies its exact output separately. An interrupted started dispatch becomes uncertain; explicit reconciliation is required. Attempt fencing does not fence external effects. Checkpoint restore is logical context rollback, not filesystem or API rollback. This public core does not include a sandbox. The original bubblewrap adapter is excluded because live namespace isolation could not be verified in the test environment (NETLINK_ROUTE unavailable). Run only explicitly trusted workers in a dedicated workspace. No LOKI, private federation, external providers or production credentials are included.

Design inspiration: Herdr (Apache-2.0) and T3 Code (MIT); no upstream source was copied.

[RSAL 1.0](LICENSE), source-available.

## Licensing
Prospective releases follow [RSAL 1.0](LICENSE): free internal commercial use for up to two human users; commercial licensing from the third. AI agents do not count as people. Prior MIT grants remain valid; see [historical notice](LICENSE-LEGACY-MIT.txt). Paid subscriptions follow the [commercial policy](https://github.com/rrglab/rrglab/blob/main/COMMERCIAL-SUBSCRIPTION-POLICY.txt).
