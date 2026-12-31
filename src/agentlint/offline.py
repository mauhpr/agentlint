"""Run trusted project argv with direct network access denied for the process tree.

Filesystem access and indirect effects through host services remain possible.
Keep the bootstrap independent of site packages and the checkout. Checks may
run in multithreaded hosts, where Python in preexec_fn could deadlock.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping, Sequence

if __name__ != "__main__":
    import selectors
    import subprocess
    import time

_ENV_PREFIX = "AGENTLINT_CHILD_"
_MAC_PROFILE = "(version 1)(allow default)(deny network*)"


class OfflineUnavailable(OSError):
    """The operating system could not establish the requested network policy."""


def _linux_filter() -> None:
    import ctypes
    import errno

    # libseccomp selects the native ABI and rejects other architectures by default.
    # Its default no_new_privs setting makes filters survive unprivileged exec.
    lib = ctypes.CDLL("libseccomp.so.2")
    lib.seccomp_init.restype = ctypes.c_void_p
    allow = 0x7FFF0000  # SCMP_ACT_ALLOW
    deny = 0x00050000 | errno.EPERM  # SCMP_ACT_ERRNO(EPERM)
    context = ctypes.c_void_p(lib.seccomp_init(allow))
    if not context:
        raise OSError("seccomp initialization failed")
    try:
        # Cover asynchronous network operations and acquisition of external
        # descriptors too. Allow local socketpair creation for event loops.
        calls = (
            b"socket connect bind listen accept accept4 sendto sendmsg sendmmsg "
            b"io_uring_setup io_uring_enter io_uring_register pidfd_getfd ptrace"
        )
        for call in calls.split():
            number = lib.seccomp_syscall_resolve_name(call)
            if number == -1 or lib.seccomp_rule_add(context, deny, number, 0):
                raise OSError(f"seccomp cannot block {call.decode()}")
        if lib.seccomp_load(context):
            raise OSError("seccomp filter installation failed")
    finally:
        lib.seccomp_release(context)


def _check_boundary() -> None:
    import socket
    import stat

    # Socket restrictions can apply only at acquisition, so reject existing
    # connections on stdio. No other caller descriptors survive the launch.
    if any(stat.S_ISSOCK(os.fstat(fd).st_mode) for fd in (0, 1, 2)):
        raise OSError("socket-backed standard stream")
    try:
        # macOS denies bind, Linux denies socket creation. Never transmit data.
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
    except PermissionError:
        return
    raise OSError("loopback bind unexpectedly permitted")


def _bootstrap() -> None:
    import signal

    status = int(sys.argv[1])
    cwd, *argv = sys.argv[2:]
    os.set_inheritable(status, False)
    try:
        if sys.platform == "linux":
            _linux_filter()
        _check_boundary()
        env = {k[len(_ENV_PREFIX) :]: v for k, v in os.environ.items() if k.startswith(_ENV_PREFIX)}
        for name in ("SIGPIPE", "SIGXFZ", "SIGXFSZ"):
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), signal.SIG_DFL)
    except Exception as exc:
        os.write(status, str(exc).encode(errors="replace")[:512])
        os._exit(1)

    # Successful exec closes the private pipe. Neither command diagnostics
    # nor a particular exit code can be mistaken for launcher failures.
    try:
        os.chdir(cwd)
    except OSError as exc:
        os.write(status, f"cwd {exc.errno}".encode())
        os._exit(1)
    os.write(status, b"exec ")
    try:
        os.execvpe(argv[0], argv, env)
    except OSError as exc:
        os.write(status, str(exc.errno).encode())
        os._exit(1)


def stop_group(proc: subprocess.Popen) -> None:
    """Stop a timed command and its ordinary descendants in our private session."""
    import signal

    # Don't target a process group once the leader has already been reaped.
    if proc.returncode is None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()


def _startup(status, argv, deadline: float) -> bytes:
    """Wait for the exact message and EOF. A partial exec marker is not proof."""
    start = time.perf_counter()
    message = bytearray()
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(status, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.perf_counter()
                if remaining <= 0 or not selector.select(remaining):
                    raise subprocess.TimeoutExpired(argv, max(0, deadline - start))
                chunk = os.read(status.fileno(), 1024)
                if not chunk:
                    return bytes(message)
                message.extend(chunk)
    except OSError as exc:
        raise OfflineUnavailable("Cannot confirm offline execution") from exc


def popen_offline(
    argv: Sequence[str],
    *,
    cwd: str | os.PathLike[str] | None = None,
    env: Mapping[str, str] | None = None,
    stdin=None,
    stdout=None,
    stderr=None,
    text: bool = False,
    errors: str | None = None,
    deadline: float | None = None,
    start_new_session: bool = False,
) -> subprocess.Popen:
    """Start a literal command only after receiving proof of policy installation."""
    if sys.platform not in {"linux", "darwin"}:
        raise OfflineUnavailable(f"Offline execution unavailable on {sys.platform}")
    if not isinstance(argv, (list, tuple)) or not argv or not argv[0]:
        raise ValueError("Expected a nonempty argv list or tuple")
    start = time.perf_counter()
    if deadline is not None and deadline <= start:
        raise subprocess.TimeoutExpired(argv, 0)

    # Neither the loader nor the bootstrap interpreter should execute project
    # code (e.g. LD_PRELOAD, PYTHONPATH, sitecustomize) before isolation.
    child_env = os.environ if env is None else env
    launch_env = {_ENV_PREFIX + key: value for key, value in child_env.items()}
    prefix = ["/usr/bin/sandbox-exec", "-p", _MAC_PROFILE] if sys.platform == "darwin" else []
    helper = [*prefix, os.path.realpath(sys.executable), "-I", "-S", os.path.abspath(__file__)]
    directory = os.getcwd() if cwd is None else os.fspath(cwd)
    if directory and not os.path.isabs(directory):
        directory = os.path.join(os.getcwd(), directory)
    isolated = start_new_session or deadline is not None
    reader, writer = os.pipe()
    with os.fdopen(reader, "rb") as status:
        try:
            proc = subprocess.Popen(
                [*helper, str(writer), directory, *argv],
                cwd="/",
                env=launch_env,
                pass_fds=(writer,),
                start_new_session=isolated,
                stdin=stdin,
                stdout=stdout,
                stderr=stderr,
                text=text,
                errors=errors,
            )
        except OSError as exc:
            raise OfflineUnavailable(f"Offline launcher unavailable: {exc}") from exc
        finally:
            os.close(writer)
        proc.args = argv
        try:
            try:
                message = _startup(
                    status, argv, min(deadline, start + 10) if deadline is not None else start + 10
                )
            except subprocess.TimeoutExpired as exc:
                if deadline is None or deadline > start + 10:
                    raise OfflineUnavailable("Offline launcher confirmation timed out") from exc
                raise
            if message == b"exec ":
                return proc
            stage, _, value = message.partition(b" ")
            if stage in {b"cwd", b"exec"} and value.isdigit():
                code = int(value)
                filename = directory if stage == b"cwd" else argv[0]
                raise OSError(code, os.strerror(code), filename)
            detail = message.decode(errors="replace") or "launcher exited before confirmation"
            raise OfflineUnavailable(f"Offline execution unavailable: {detail}")
        except BaseException:
            with proc:
                if isolated:
                    stop_group(proc)
                else:
                    proc.kill()
            raise


def run_offline(
    argv: Sequence[str],
    *,
    capture_output: bool = False,
    input: str | bytes | None = None,
    timeout: float | None = None,
    check: bool = False,
    **kwargs,
) -> subprocess.CompletedProcess:
    """Run to completion with the same policy as streaming commands."""
    if capture_output:
        if kwargs.get("stdout") is not None or kwargs.get("stderr") is not None:
            raise ValueError("capture_output cannot be combined with stdout or stderr")
        kwargs.update(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if input is not None:
        if kwargs.get("stdin") is not None:
            raise ValueError("input cannot be combined with stdin")
        kwargs["stdin"] = subprocess.PIPE
    deadline = time.perf_counter() + timeout if timeout is not None else None
    with popen_offline(argv, deadline=deadline, **kwargs) as proc:
        try:
            remaining = None if deadline is None else max(0, deadline - time.perf_counter())
            stdout, stderr = proc.communicate(input, timeout=remaining)
        except BaseException:
            if deadline is None:
                proc.kill()
            else:
                stop_group(proc)
            raise
        result = subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr)
        if check:
            result.check_returncode()
        return result


if __name__ == "__main__":
    _bootstrap()
