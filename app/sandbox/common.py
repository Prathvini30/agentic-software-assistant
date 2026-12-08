"""Shared building blocks of the Docker sandbox: errors, limits, bounded output capture,
container cleanup, and the Docker/image readiness check."""
import subprocess
import threading
from dataclasses import dataclass

CONTAINER_PREFIX = "agentic-sbx-"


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


class OutputCapture(threading.Thread):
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


def force_remove(name: str) -> None:
    """Remove a container no matter what. Never raises."""
    try:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        pass


def check_image(image: str, build_hint: str) -> tuple[bool, str]:
    """Is Docker running and is the given image built?"""
    options = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": 30,
    }
    try:
        server = subprocess.run(
            ["docker", "version", "--format", "{{.Server.Version}}"], **options
        )
        if server.returncode != 0:
            return False, (
                "Docker is installed but not running. "
                "Start Docker Desktop and wait for 'Engine running'."
            )
        inspect = subprocess.run(["docker", "image", "inspect", image], **options)
    except FileNotFoundError:
        return False, "Docker is not installed or is not on PATH."
    except subprocess.TimeoutExpired:
        return False, "Docker did not respond in time."

    if inspect.returncode != 0:
        return False, f"Sandbox image '{image}' was not found. Build it with: {build_hint}"
    return True, "ok"