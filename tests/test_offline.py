"""Offline launch checks use only local loopback binds, never network requests."""

from __future__ import annotations

import ctypes
import errno
import json
import shutil
import signal
import socket
import stat
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from agentlint import offline
from agentlint.offline import OfflineUnavailable, popen_offline, run_offline

supported = pytest.mark.skipif(sys.platform not in {"linux", "darwin"}, reason="unsupported OS")


@supported
def test_literal_argv_environment_cwd_and_streams(tmp_path):
    script = """
import json, os, sys
env = {key: os.environ[key] for key in ('PATH', 'AGENTLINT_CHILD_X', 'LC_ALL')}
print(json.dumps([sys.argv[1:], os.getcwd(), env, sys.stdin.read()]))
sys.stderr.buffer.write(b'bad byte: \\xff')
sys.exit(73)
"""
    args = [sys.executable, "-I", "-S", "-c", script, "", "-p", "a b", "$(touch nope)", "🌲"]
    env = {"PATH": "/absent", "AGENTLINT_CHILD_X": "a=b", "LC_ALL": "C"}
    result = run_offline(
        args,
        cwd=tmp_path,
        env=env,
        input="line\n",
        capture_output=True,
        text=True,
        errors="replace",
    )
    assert result.args == args
    assert result.returncode == 73
    assert json.loads(result.stdout) == [args[5:], str(tmp_path.resolve()), env, "line\n"]
    assert result.stderr == "bad byte: �"
    assert not (tmp_path / "nope").exists()


@supported
def test_streaming_combines_output_and_preserves_exit(tmp_path):
    argv = ("/bin/sh", "-c", "printf out; printf err >&2; exit 1")
    with popen_offline(argv, cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as p:
        assert p.args == argv
        assert p.stdout.read() == b"outerr"
        assert p.wait() == 1
    with pytest.raises(subprocess.CalledProcessError) as failure:
        run_offline(argv, check=True, capture_output=True)
    assert failure.value.cmd == argv
    assert failure.value.stdout == b"out"
    assert failure.value.stderr == b"err"


@supported
def test_python_and_child_processes_denied():
    probe = """
import socket
try:
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
except PermissionError:
    print('denied', flush=True)
else:
    raise SystemExit('unexpectedly bound loopback')
"""
    script = (
        probe
        + """
import subprocess, sys
subprocess.run([sys.executable, '-I', '-c', sys.argv[1]], check=True)
"""
    )
    result = run_offline(
        [sys.executable, "-I", "-c", script, probe], check=True, capture_output=True
    )
    assert result.stdout == b"denied\ndenied\n"
    assert result.stderr == b""


@supported
@pytest.mark.skipif(shutil.which("cc") is None, reason="requires a C compiler")
def test_native_descendant_cannot_bind(tmp_path):
    native = tmp_path / "probe"
    source = """
#include <errno.h>
#include <netinet/in.h>
#include <sys/socket.h>
int main(void) {
    struct sockaddr_in addr = {.sin_family = AF_INET};
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd >= 0 && bind(fd, (struct sockaddr *)&addr, sizeof(addr)) == 0) return 1;
    return (errno == EPERM || errno == EACCES) ? 0 : 2;
}
"""
    compiler = ["xcrun", "--sdk", "macosx", "cc"] if sys.platform == "darwin" else ["cc"]
    subprocess.run([*compiler, "-x", "c", "-", "-o", native], input=source, text=True, check=True)
    run_offline(["/bin/sh", "-c", "./probe; exit $?", "sh"], cwd=tmp_path, check=True)


@supported
def test_bootstrap_ignores_project_python_and_path(tmp_path):
    for name in ("sitecustomize", "signal", "ctypes", "socket"):
        (tmp_path / f"{name}.py").write_text("open('premature', 'w').close()")
    env = {"PATH": str(tmp_path), "PYTHONPATH": str(tmp_path), "PYTHONHOME": str(tmp_path)}
    run_offline(["/bin/echo", "ok"], cwd=tmp_path, env=env, check=True, capture_output=True)
    assert not (tmp_path / "premature").exists()


@supported
def test_command_not_found_and_timeout_are_not_policy_failures(tmp_path):
    with pytest.raises(FileNotFoundError, match="missing-project-command"):
        run_offline(["./missing-project-command"], cwd=tmp_path)
    with pytest.raises(FileNotFoundError, match="missing-directory"):
        run_offline(["/bin/true"], cwd=tmp_path / "missing-directory")
    with pytest.raises(subprocess.TimeoutExpired) as timeout:
        run_offline(["/bin/sleep", "10"], timeout=0.01)
    assert timeout.value.cmd == ["/bin/sleep", "10"]


@supported
def test_rejects_existing_socket_before_command_runs(tmp_path):
    left, right = socket.socketpair()
    with left, right, pytest.raises(OfflineUnavailable, match="socket-backed"):
        popen_offline(["/bin/sh", "-c", "echo ran > marker"], cwd=tmp_path, stdin=left)
    assert not (tmp_path / "marker").exists()


@supported
def test_launcher_must_confirm_before_success(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "executable", "/usr/bin/true")
    with pytest.raises(OfflineUnavailable, match="before confirmation"):
        run_offline(["/bin/sh", "-c", "echo ran > marker"], cwd=tmp_path)
    assert not (tmp_path / "marker").exists()


def test_unsupported_os_or_missing_launcher_never_falls_back(monkeypatch):
    launch = Mock(side_effect=FileNotFoundError("launcher missing"))
    monkeypatch.setattr(subprocess, "Popen", launch)
    monkeypatch.setattr(sys, "platform", "win32")
    with pytest.raises(OfflineUnavailable, match="win32"):
        run_offline(["command"])
    launch.assert_not_called()
    monkeypatch.setattr(sys, "platform", "darwin")
    with pytest.raises(OfflineUnavailable, match="launcher missing"):
        popen_offline(["command"])
    launch.assert_called_once()
    command = launch.call_args.args[0]
    assert command[0] == "/usr/bin/sandbox-exec"
    assert "(deny network*)" in command[2]


def test_rejects_shell_or_conflicting_stream_controls():
    with pytest.raises(ValueError, match="argv"):
        run_offline("echo hello")
    with pytest.raises(TypeError, match="shell"):
        run_offline(["echo"], shell=True)
    with pytest.raises(ValueError, match="capture_output"):
        run_offline(["echo"], capture_output=True, stdout=subprocess.PIPE)
    with pytest.raises(ValueError, match="input"):
        run_offline(["echo"], input=b"", stdin=subprocess.PIPE)


@pytest.mark.parametrize(
    ("operation", "message"),
    [
        ("seccomp_init", "initialization"),
        ("seccomp_syscall_resolve_name", "cannot block"),
        ("seccomp_rule_add", "cannot block"),
        ("seccomp_load", "installation"),
    ],
)
def test_linux_policy_fails_closed_at_each_stage(monkeypatch, operation, message):
    lib = Mock()
    lib.seccomp_init.return_value = 1
    lib.seccomp_syscall_resolve_name.return_value = 42
    lib.seccomp_rule_add.return_value = 0
    getattr(lib, operation).return_value = 0 if operation == "seccomp_init" else -1
    monkeypatch.setattr(ctypes, "CDLL", lambda _: lib)
    with pytest.raises(OSError, match=message):
        offline._linux_filter()
    if operation != "seccomp_init":
        lib.seccomp_release.assert_called_once()
    if operation == "seccomp_load":
        calls = {call.args[0] for call in lib.seccomp_syscall_resolve_name.call_args_list}
        assert {b"socket", b"connect", b"io_uring_setup", b"pidfd_getfd"} <= calls
        assert lib.seccomp_rule_add.call_args.args[1] == 0x00050000 | errno.EPERM


@pytest.mark.parametrize("failure", ["permitted", "socket", "cwd", "exec"])
def test_bootstrap_never_enters_checkout_before_denial(monkeypatch, failure):
    # Exercise the isolated helper's protocol without changing the test process.
    child = Mock()
    child.environ = {"AGENTLINT_CHILD_PATH": "local", "OTHER": "not passed"}
    child.fstat.return_value.st_mode = stat.S_IFSOCK if failure == "socket" else stat.S_IFREG
    child._exit.side_effect = SystemExit(1)
    child.execvpe.side_effect = FileNotFoundError(errno.ENOENT, "command missing")
    if failure == "cwd":
        child.chdir.side_effect = FileNotFoundError(errno.ENOENT, "directory missing")
    launch = SimpleNamespace(platform="linux", argv=["helper", "5", "/checkout", "command"])
    monkeypatch.setattr(offline, "os", child)
    monkeypatch.setattr(offline, "sys", launch)
    monkeypatch.setattr(signal, "signal", Mock())
    probe = MagicMock()
    if failure != "permitted":
        probe.return_value.__enter__.return_value.bind.side_effect = PermissionError
    monkeypatch.setattr(socket, "socket", probe)
    lib = Mock()
    lib.seccomp_init.return_value = 1
    lib.seccomp_syscall_resolve_name.return_value = 42
    lib.seccomp_rule_add.return_value = lib.seccomp_load.return_value = 0
    monkeypatch.setattr(ctypes, "CDLL", lambda _: lib)
    with pytest.raises(SystemExit):
        offline._bootstrap()
    lib.seccomp_load.assert_called_once()
    child.set_inheritable.assert_called_once_with(5, False)
    message = b"".join(call.args[1] for call in child.write.call_args_list)
    if failure in {"permitted", "socket"}:
        child.chdir.assert_not_called()
        assert failure.encode() in message
    if failure != "exec":
        child.execvpe.assert_not_called()
    else:
        child.execvpe.assert_called_once_with("command", ["command"], {"PATH": "local"})
    if failure in {"cwd", "exec"}:
        assert message == f"{failure} {errno.ENOENT}".encode()


@supported
@pytest.mark.parametrize("partial", [b"", b"exec "])
def test_launcher_must_finish_the_handshake_before_the_deadline(monkeypatch, partial):
    import time

    original = subprocess.Popen

    def stalled(argv, **kwargs):
        script = (
            "import os, sys, time; os.write(int(sys.argv[1]), " + repr(partial) + "); time.sleep(3)"
        )
        return original([sys.executable, "-I", "-c", script, str(kwargs["pass_fds"][0])], **kwargs)

    monkeypatch.setattr(subprocess, "Popen", stalled)
    start = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        run_offline(["/bin/true"], timeout=0.3)
    assert time.monotonic() - start < 2


@supported
def test_timeout_cleans_up_progeny_of_a_slow_command(tmp_path):
    import fcntl
    import time

    # A file lock proves the grandchild ran and has stopped without PID reuse races.
    child = """
import fcntl, time
with open("claimed", "w") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    lock.write("running")
    lock.flush()
    time.sleep(4)
"""
    parent = "import subprocess,sys; subprocess.run([sys.executable, '-I', '-c', sys.argv[1]])"
    with pytest.raises(subprocess.TimeoutExpired):
        run_offline(
            [sys.executable, "-I", "-c", parent, child],
            timeout=1.5,
            cwd=tmp_path,
            capture_output=True,
        )
    with (tmp_path / "claimed").open() as lock:
        assert lock.read() == "running"
        end = time.monotonic() + 1
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > end:
                    pytest.fail("Timed out child is still running")
                time.sleep(0.01)


def test_windows_reports_unsupported_before_validating_command_shape(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    with pytest.raises(OfflineUnavailable, match="win32"):
        popen_offline("runner file.txt")
