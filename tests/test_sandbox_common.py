import io
import subprocess

from app.sandbox import common


def _fake_run(codes):
    iterator = iter(codes)

    def fake(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, next(iterator), stdout="", stderr="")

    return fake


def test_check_image_docker_missing(monkeypatch):
    def boom(*args, **kwargs):
        raise FileNotFoundError()

    monkeypatch.setattr(common.subprocess, "run", boom)
    ok, message = common.check_image("img:1", "docker build .")
    assert not ok and "not installed" in message


def test_check_image_docker_not_running(monkeypatch):
    monkeypatch.setattr(common.subprocess, "run", _fake_run([1]))
    ok, message = common.check_image("img:1", "docker build .")
    assert not ok and "not running" in message


def test_check_image_docker_times_out(monkeypatch):
    def slow(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, 30)

    monkeypatch.setattr(common.subprocess, "run", slow)
    ok, message = common.check_image("img:1", "docker build .")
    assert not ok and "did not respond" in message


def test_check_image_missing_image_includes_build_hint(monkeypatch):
    monkeypatch.setattr(common.subprocess, "run", _fake_run([0, 1]))
    ok, message = common.check_image("img:1", "docker build -t img:1 .")
    assert not ok and "img:1" in message and "docker build -t img:1 ." in message


def test_check_image_ready(monkeypatch):
    monkeypatch.setattr(common.subprocess, "run", _fake_run([0, 0]))
    assert common.check_image("img:1", "docker build .") == (True, "ok")


def test_capture_keeps_only_head_and_tail():
    data = b"H" * 100 + b"M" * 1_000_000 + b"T" * 50
    capture = common.OutputCapture(io.BytesIO(data), head_limit=100, tail_limit=50)
    capture.run()
    text = capture.text()
    assert capture.truncated
    assert text.startswith("H" * 100)
    assert text.endswith("T" * 50)
    assert len(text) < 300


def test_capture_small_output_is_complete():
    capture = common.OutputCapture(io.BytesIO(b"hello"), head_limit=100, tail_limit=50)
    capture.run()
    assert capture.text() == "hello"
    assert not capture.truncated


def test_force_remove_never_raises(monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("no docker")

    monkeypatch.setattr(common.subprocess, "run", boom)
    common.force_remove("agentic-sbx-x")  # must not raise