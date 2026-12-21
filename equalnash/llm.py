"""LLM access through the local-first router.

Same mechanism the Quantum Curator uses: invoke ``router.cli`` in task mode
with the system and user prompts written to temp files, parse the JSON, return
the answer. Local-only by default (``allow_escalation=False``) because event
extraction is bulk work on public captions and does not warrant paid tokens.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile

from .config import get_settings

EMPTY_ANSWER_ATTEMPTS = 2


class RouterError(RuntimeError):
    pass


def complete(*, system: str, user: str, allow_escalation: bool = False) -> str:
    s = get_settings()
    router_python = os.path.expanduser(s.router_python)
    router_cwd = os.path.expanduser(s.router_cli_cwd)

    sys_fd, sys_path = tempfile.mkstemp(prefix="en_sys_", suffix=".txt")
    usr_fd, usr_path = tempfile.mkstemp(prefix="en_usr_", suffix=".txt")
    try:
        with os.fdopen(sys_fd, "w", encoding="utf-8") as f:
            f.write(system)
        with os.fdopen(usr_fd, "w", encoding="utf-8") as f:
            f.write(user)

        cmd = [
            router_python,
            "-m",
            "router.cli",
            "--task",
            "--system-file",
            sys_path,
            "--task-file",
            usr_path,
        ]
        if not allow_escalation:
            cmd.append("--no-escalate")
        cmd.append("--json")

        attempt = 0
        while True:
            attempt += 1
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=router_cwd,
                    capture_output=True,
                    text=True,
                    timeout=float(s.router_timeout_sec),
                )
            except subprocess.TimeoutExpired as exc:
                raise RouterError(f"router timed out after {s.router_timeout_sec}s") from exc
            except OSError as exc:
                raise RouterError(f"router launch failed: {exc}") from exc
            if proc.returncode != 0:
                raise RouterError(f"router exited {proc.returncode}: {proc.stderr.strip()[:400]}")
            try:
                payload = json.loads(proc.stdout)
            except json.JSONDecodeError as exc:
                raise RouterError(f"router emitted non-JSON: {proc.stdout.strip()[:400]}") from exc
            answer = payload.get("answer", "")
            if isinstance(answer, str) and answer.strip():
                return answer
            if attempt < EMPTY_ANSWER_ATTEMPTS:
                continue
            tier = (payload.get("provenance") or {}).get("tier", "?")
            raise RouterError(f"router returned empty answer (tier={tier}) after {attempt} tries")
    finally:
        for path in (sys_path, usr_path):
            try:
                os.unlink(path)
            except OSError:
                # Already removed; the OS cleans the temp dir regardless.
                pass
