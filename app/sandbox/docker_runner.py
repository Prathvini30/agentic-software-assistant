"""Runs generated pytest files inside a locked-down Docker container.

Never uses a shell: the docker command is a list of arguments. The project
folder is mounted READ-ONLY, the network is disabled, and resources are capped.
"""
import json
import re
import secrets
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

IMAGE = "agentic-sandbox:1"
CONTAINER_PREFIX = "agentic-sbx-"
_COUNT_KEYS = ("passed", "failed", "error", "skipped")


class SandboxError(RuntimeError):
    """Infrastructure problem: Docker missing, image missing, bad path, ..."""


@dataclass(frozen=True)
class SandboxLimits:
    timeout_seconds: int = 60  # whole run, including container start-up
    memory_mb: int = 256
    cpus: float = 1.0
    pids: int = 64
    tmp_mb: int = 16
    head_bytes: int = 64_000  # output kept from the start
    tail_bytes: int = 256_000  # output kept from the end (holds the result line)


@dataclass
class SandboxRun:
    exit_code: int | None
    timed_out: bool
    duration_seconds: float
    stdout: str
    stderr: str
    summary: dict | None  # parsed result line from the in-container harness
    truncated: bool


def check_sandbox(image: str = IMAGE) -> tuple[bool, str]:
    """Is Docker running and is the sandbox image built?"""
    options = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace", "timeout": 30}
    try:
        server = subprocess.run(
            ["docker", "version", "--format", "{{.Server.Version}}"], **options
        )
    except FileNotFoundError:
        return False, "Docker is not installed or is not on PATH."
    except subprocess.TimeoutExpired:
        return False, "Docker did not respond in time."
    if server.returncode != 0:
        return False, "Docker is installed but not running. Start Docker Desktop and wait for 'Engine running'."

    inspect = subprocess.run(["docker", "image", "inspect", image], **options)
    if inspect.returncode != 0:
        return False, f"Sandbox image '{image}' was not found. Build it with: docker build -t {image} docker/sandbox"
    return True, "ok"


def build_command(
    host_dir: str, name: str, nonce: str, limits: SandboxLimits, image: str
) -> list[str]:
    return [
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
        "-e", "PYTHONPATH=/work",
        "--mount", f"type=bind,source={host_dir},target=/work,readonly",
        "-w", "/work",
        image,
        "python", "/opt/harness/runner.py",
    ]


def _valid_summary(data) -> bool:
    if not isinstance(data, dict):
        return False
    counts = data.get("counts")
    if not isinstance(counts, dict):
        return False
    for key in _COUNT_KEYS:
        value = counts.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            return False
    return True


def parse_output(stdout: str, nonce: str) -> tuple[dict | None, str]:
    """Find the harness result line (matching our nonce). Returns (summary, other output)."""
    pattern = re.compile(rf"^@@RESULT:{re.escape(nonce)}@@(.*)@@END@@$")
    summary = None
    kept: list[str] = []
    for line in stdout.splitlines():
        match = pattern.match(line)
        if match:
            try:
                data = json.loads(match.group(1))
            except ValueError:
                data = None
            if _valid_summary(data):
                summary = data  # the last valid line wins
                continue
        kept.append(line)
    return summary, "\n".join(kept)


class _Capture(threading.Thread):
    """Reads a stream, keeping only the first and last part (bounded memory)."""

    def __init__(self, stream, head_limit: int, tail_limit: int):
        super().__init__(daemon=True)
        self.stream = stream
        self.head_limit = head_limit
        self.tail_limit = tail_limit
        self.head = bytearray()
        self.tail = b""
        self.truncated = False

    def run(self) -> None:
        while True:
            chunk = self.stream.read1(8192)
            if not chunk:
                break
            room = self.head_limit - len(self.head)
            if room > 0:
                self.head += chunk[:room]
                chunk = chunk[room:]
            if chunk:
                combined = self.tail + chunk
                if len(combined) > self.tail_limit:
                    self.truncated = True
                self.tail = combined[-self.tail_limit:]

    def text(self) -> str:
        head = bytes(self.head).decode("utf-8", errors="replace")
        tail = self.tail.decode("utf-8", errors="replace")
        if self.truncated:
            return head + "\n[... output truncated ...]\n" + tail
        return head + tail


def _force_remove(name: str) -> None:
    try:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        pass


def run_in_sandbox(
    host_dir, limits: SandboxLimits | None = None, image: str = IMAGE
) -> SandboxRun:
    limits = limits or SandboxLimits()
    host = Path(host_dir).resolve()
    if not host.is_dir():
        raise SandboxError(f"Project folder does not exist: {host}")
    host_str = str(host)
    if "," in host_str:
        raise SandboxError("The project path must not contain commas.")

    nonce = secrets.token_hex(12)
    name = CONTAINER_PREFIX + secrets.token_hex(6)
    command = build_command(host_str, name, nonce, limits, image)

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
    summary, stdout = parse_output(out.text(), nonce)
    stderr = err.text()
    if timed_out:
        summary = None  # never trust partial results from a run that was stopped

    if not timed_out and summary is None and proc.returncode in (125, 126, 127):
        raise SandboxError(f"Docker could not start the container: {stderr.strip()[:500]}")

    return SandboxRun(
        exit_code=None if timed_out else proc.returncode,
        timed_out=timed_out,
        duration_seconds=duration,
        stdout=stdout,
        stderr=stderr,
        summary=summary,
        truncated=out.truncated or err.truncated,
    )