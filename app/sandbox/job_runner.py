"""Runs a TRUSTED analysis job in a locked-down container with a read-only data mount.

Same isolation as the test sandbox: no network, read-only root, dropped capabilities,
non-root user, memory/CPU/process limits, bounded output, forced cleanup, nonce-marked result.
"""
import json
import re
import secrets
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from app.sandbox.docker_runner import (
    CONTAINER_PREFIX,
    SandboxError,
    SandboxLimits,
    _Capture,
    _force_remove,
    check_sandbox,
)

IMAGE = "agentic-analyst:1"
BUILD_HINT = "docker build -t agentic-analyst:1 -f docker/analyst/Dockerfile ."
_ENV_NAME = re.compile(r"[A-Z][A-Z_]{0,31}")
_ENV_VALUE = re.compile(r"[A-Za-z0-9_.\-]{1,32}")


@dataclass
class JobRun:
    exit_code: int | None
    timed_out: bool
    duration_seconds: float
    stdout: str
    stderr: str
    result: dict | None  # the parsed result line, if the container produced a valid one
    truncated: bool


def check_job_image(image: str = IMAGE) -> tuple[bool, str]:
    ok, message = check_sandbox(image)
    if not ok:
        message = message.replace(f"docker build -t {image} docker/sandbox", BUILD_HINT)
    return ok, message


def build_job_command(
    host_dir: str, name: str, nonce: str, env: dict, limits: SandboxLimits, image: str = IMAGE
) -> list[str]:
    command = [
        "docker", "run", "--rm",
        "--name", name,
        "--pull", "never",
        "--network", "none",
        "--memory", f"{limits.memory_mb}m",
        "--memory-swap", f"{limits.memory_mb}m",
        "--cpus", str(limits.cpus),
        "--pids-limit", str(limits.pids),
        "--read-only",
        "--tmpfs", f"/tmp:rw,noexec,nosuid,size={limits.tmp_mb}m",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        "--user", "65534:65534",
        "-e", f"SANDBOX_NONCE={nonce}",
    ]
    for key in sorted(env):
        value = str(env[key])
        if not _ENV_NAME.fullmatch(key) or not _ENV_VALUE.fullmatch(value):
            raise SandboxError(f"Unsafe job setting: {key!r}")
        command += ["-e", f"{key}={value}"]
    command += [
        "--mount", f"type=bind,source={host_dir},target=/data,readonly",
        "-w", "/tmp",
        image,
        "python", "/opt/harness/container_entry.py",
    ]
    return command


def parse_job_output(stdout: str, nonce: str) -> tuple[dict | None, str]:
    """Find the result line carrying OUR nonce. The last valid one wins."""
    pattern = re.compile(rf"^@@RESULT:{re.escape(nonce)}@@(.*)@@END@@$")
    result = None
    kept: list[str] = []
    for line in stdout.splitlines():
        match = pattern.match(line)
        if match:
            try:
                data = json.loads(match.group(1))
            except ValueError:
                data = None
            if isinstance(data, dict) and isinstance(data.get("ok"), bool):
                result = data
                continue
        kept.append(line)
    return result, "\n".join(kept)


def run_job(
    host_dir, env: dict, limits: SandboxLimits | None = None, image: str = IMAGE
) -> JobRun:
    limits = limits or SandboxLimits()
    host = Path(host_dir).resolve()
    if not host.is_dir():
        raise SandboxError(f"Data folder does not exist: {host}")
    host_str = str(host)
    if "," in host_str:
        raise SandboxError("The data path must not contain commas.")

    nonce = secrets.token_hex(12)
    name = CONTAINER_PREFIX + secrets.token_hex(6)
    command = build_job_command(host_str, name, nonce, env, limits, image)

    started = time.monotonic()
    try:
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except FileNotFoundError as exc:
        raise SandboxError("Docker CLI not found. Is Docker installed?") from exc

    out = _Capture(proc.stdout, limits.head_bytes, limits.tail_bytes)
    err = _Capture(proc.stderr, limits.head_bytes, limits.tail_bytes)
    out.start()
    err.start()

    timed_out = False
    try:
        proc.wait(timeout=limits.timeout_seconds)
    except subprocess.TimeoutExpired:
        timed_out = True
        proc.kill()
    finally:
        _force_remove(name)  # no container may survive this call
    proc.wait()
    out.join(10)
    err.join(10)

    duration = time.monotonic() - started
    result, stdout = parse_job_output(out.text(), nonce)
    stderr = err.text()
    if timed_out:
        result = None  # never trust partial results from a run that was stopped

    if not timed_out and result is None and proc.returncode in (125, 126, 127):
        raise SandboxError(f"Docker could not start the container: {stderr.strip()[:500]}")

    return JobRun(
        exit_code=None if timed_out else proc.returncode,
        timed_out=timed_out,
        duration_seconds=duration,
        stdout=stdout,
        stderr=stderr,
        result=result,
        truncated=out.truncated or err.truncated,
    )