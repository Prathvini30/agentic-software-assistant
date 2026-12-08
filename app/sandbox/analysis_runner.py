"""Host side of the analysis sandbox: runs UNTRUSTED analysis code in a locked-down container.

Two read-only mounts (the dataset at /data, the code at /job), no network, read-only root,
no capabilities, non-root, resource limits, bounded output, forced cleanup. The result-line
nonce is sent over STDIN, so it is never in a command line or an environment variable.
"""
import re
import secrets
import subprocess
import tempfile
import time
from pathlib import Path

from app.sandbox.common import (
    CONTAINER_PREFIX,
    OutputCapture,
    SandboxError,
    SandboxLimits,
    force_remove,
)
from app.sandbox.job_runner import IMAGE, JobRun, parse_job_output

ANALYSIS_LIMITS = SandboxLimits(
    timeout_seconds=60,
    memory_mb=512,
    cpus=1.0,
    pids=64,
    tmp_mb=64,
    head_bytes=64_000,
    tail_bytes=6_000_000,  # the result line carries base64 charts and must survive
)
_ENV_NAME = re.compile(r"[A-Z][A-Z_]{0,31}")
_ENV_VALUE = re.compile(r"[A-Za-z0-9_.\-]{1,32}")


def env_args(env: dict) -> list[str]:
    args: list[str] = []
    for key in sorted(env):
        value = str(env[key])
        if not _ENV_NAME.fullmatch(key) or not _ENV_VALUE.fullmatch(value):
            raise SandboxError(f"Unsafe job setting: {key!r}")
        args += ["-e", f"{key}={value}"]
    return args


def build_analysis_command(
    data_dir: str,
    job_dir: str,
    name: str,
    env: dict,
    limits: SandboxLimits,
    image: str = IMAGE,
) -> list[str]:
    return [
        "docker", "run", "--rm", "-i",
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
        *env_args(env),
        "--mount", f"type=bind,source={data_dir},target=/data,readonly",
        "--mount", f"type=bind,source={job_dir},target=/job,readonly",
        "-w", "/tmp",
        image,
        "python", "/opt/harness/harness.py",
    ]


def run_analysis_job(
    data_dir, code: str, env: dict, limits: SandboxLimits | None = None, image: str = IMAGE
) -> JobRun:
    limits = limits or ANALYSIS_LIMITS
    data = Path(data_dir).resolve()
    if not data.is_dir():
        raise SandboxError(f"Data folder does not exist: {data}")
    if "," in str(data):
        raise SandboxError("The data path must not contain commas.")

    with tempfile.TemporaryDirectory(prefix="analysis_job_", ignore_cleanup_errors=True) as job:
        job_dir = Path(job).resolve()
        if "," in str(job_dir):
            raise SandboxError("The temporary job path must not contain commas.")
        (job_dir / "analysis.py").write_text(code, encoding="utf-8", newline="\n")

        nonce = secrets.token_hex(12)
        name = CONTAINER_PREFIX + secrets.token_hex(6)
        command = build_analysis_command(str(data), str(job_dir), name, env, limits, image)

        started = time.monotonic()
        try:
            proc = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise SandboxError("Docker CLI not found. Is Docker installed?") from exc

        out = OutputCapture(proc.stdout, limits.head_bytes, limits.tail_bytes)
        err = OutputCapture(proc.stderr, limits.head_bytes, limits.tail_bytes)
        out.start()
        err.start()
        try:
            proc.stdin.write((nonce + "\n").encode("ascii"))
            proc.stdin.close()
        except OSError:
            pass  # the container already exited; the result handling below covers it

        timed_out = False
        try:
            proc.wait(timeout=limits.timeout_seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
        finally:
            force_remove(name)  # no container may survive this call
        proc.wait()
        out.join(10)
        err.join(10)

    duration = time.monotonic() - started
    result, stdout = parse_job_output(out.text(), nonce)
    stderr = err.text()
    if timed_out:
        result = None  # never trust a run that had to be stopped from outside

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