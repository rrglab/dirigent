"""Explicitly trusted local processes, not a security sandbox."""
import hashlib
import json
import os
import signal
import subprocess
from pathlib import Path

from .core import Dispatch, encode


class JsonProcess:
    def __init__(self, argv, cwd, *, trusted_local=False, timeout=30):
        if not trusted_local:
            raise ValueError("local process execution requires explicit trust; no sandbox")
        if not argv or not Path(cwd).is_dir() or timeout <= 0:
            raise ValueError("invalid process configuration")
        self.argv = tuple(argv)
        self.cwd = str(Path(cwd).resolve())
        self.timeout = timeout

    def execute(self, dispatch: Dispatch):
        request = {"mission_id": dispatch.mission_id, "attempt_id": dispatch.token,
                   "objective": dispatch.objective, "context": dispatch.context,
                   "model": dispatch.engine.model, "environment": dispatch.engine.environment}
        env = {"PATH": os.defpath, "LANG": "C.UTF-8"}
        process = subprocess.Popen(self.argv, cwd=self.cwd, env=env, stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   start_new_session=True)
        try:
            stdout, _ = process.communicate(json.dumps(request).encode(), timeout=self.timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.communicate()
            raise
        if process.returncode:
            raise RuntimeError(f"adapter exited {process.returncode}")
        result = json.loads(stdout)
        if not isinstance(result, dict):
            raise TypeError("adapter must return a JSON object")
        return result


class ExactVerifier:
    """Deterministic verifier: acceptance comes from the mission owner, not the adapter."""
    def verify(self, acceptance, result):
        if set(acceptance) != {"equals"} or not isinstance(acceptance["equals"], dict):
            raise ValueError("unsupported acceptance contract")
        passed = encode(result) == encode(acceptance["equals"])
        return {"passed": passed, "verifier": "exact-json-v1",
                "expected": acceptance["equals"], "observed": result}


class HerdrObserver:
    """Read-only Herdr CLI integration; never treats pane state as mission completion."""
    def __init__(self, executable="herdr", session=None):
        self.argv = [executable] + (["--session", session] if session else [])

    def snapshot(self):
        response = subprocess.run([*self.argv, "api", "snapshot"],
                                  capture_output=True, check=False, timeout=10)
        value = json.loads(response.stdout or response.stderr)
        if response.returncode or "error" in value:
            raise RuntimeError("Herdr snapshot unavailable: " + str(value.get("error", response.returncode)))
        return value


class ArtifactVerifier:
    """Read an owner-selected file independently of the agent's reported result."""
    def __init__(self, workspace):
        self.workspace = Path(workspace).resolve()

    def verify(self, acceptance, result):
        if set(acceptance) != {"artifact", "sha256"}:
            raise ValueError("unsupported artifact contract")
        path = (self.workspace / acceptance["artifact"]).resolve()
        if not path.is_relative_to(self.workspace) or not path.is_file():
            return {"passed": False, "verifier": "sha256-artifact-v1", "reason": "artifact absent or outside workspace"}
        with path.open("rb") as stream:
            observed = hashlib.file_digest(stream, "sha256").hexdigest()
        return {"passed": observed == acceptance["sha256"], "verifier": "sha256-artifact-v1",
                "expected": acceptance["sha256"], "observed": observed}
