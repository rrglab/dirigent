import argparse
import json

from .adapters import (
    ArtifactVerifier,
    ExactVerifier,
    HerdrObserver,
    JsonProcess,
)
from .core import Engine, Store, run


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="dirigent.sqlite")
    sub = parser.add_subparsers(dest="action", required=True)
    create = sub.add_parser("create")
    create.add_argument("objective")
    create.add_argument("acceptance", type=json.loads)
    create.add_argument("--requires", action="append", default=[])
    for action in ("status", "events"):
        sub.add_parser(action).add_argument("mission")
    verify = sub.add_parser("verify")
    verify.add_argument("mission")
    verify.add_argument("--workspace")
    checkpoint = sub.add_parser("checkpoint")
    checkpoint.add_argument("mission")
    checkpoint.add_argument("context", type=json.loads)
    restore = sub.add_parser("restore")
    restore.add_argument("mission")
    restore.add_argument("checkpoint")
    recover = sub.add_parser("recover")
    recover.add_argument("mission")
    recover.add_argument("token")
    recover.add_argument("reason")
    retry = sub.add_parser("retry")
    retry.add_argument("mission")
    retry.add_argument("evidence")
    sub.add_parser("herdr-snapshot").add_argument("--session")
    execute = sub.add_parser("run")
    execute.add_argument("mission")
    execute.add_argument("--engine", required=True)
    execute.add_argument("--model", required=True)
    execute.add_argument("--environment", required=True)
    execute.add_argument("--capability", action="append", default=[])
    execute.add_argument("--cwd", required=True)
    execute.add_argument("--trusted-local", action="store_true", required=True)
    execute.add_argument("argv", nargs="+")
    args = parser.parse_args()
    store = Store(args.db)
    try:
        if args.action == "create":
            output = {"id": store.create(args.objective, args.acceptance, args.requires)}
        elif args.action == "status":
            output = store.get(args.mission)
        elif args.action == "events":
            output = store.events(args.mission)
        elif args.action == "verify":
            output = {"passed": store.verify(args.mission, ArtifactVerifier(args.workspace) if args.workspace else ExactVerifier())}
        elif args.action == "checkpoint":
            output = {"checkpoint": store.checkpoint(args.mission, args.context)}
        elif args.action == "restore":
            store.restore(args.mission, args.checkpoint)
            output = store.get(args.mission)
        elif args.action == "recover":
            output = {"state": store.recover(args.mission, args.token, args.reason)}
        elif args.action == "retry":
            store.authorize_retry(args.mission, args.evidence)
            output = store.get(args.mission)
        elif args.action == "herdr-snapshot":
            output = HerdrObserver(session=args.session).snapshot()
        else:
            adapter = JsonProcess(args.argv, args.cwd, trusted_local=args.trusted_local)
            engine = Engine(args.engine, frozenset(args.capability), args.model, args.environment)
            run(store, args.mission, [engine], {engine.id: adapter})
            output = store.get(args.mission)
        print(json.dumps(output, indent=2))
    finally:
        store.close()


if __name__ == "__main__":
    main()
