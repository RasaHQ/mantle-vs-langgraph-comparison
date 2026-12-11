"""Own a native worker's loopback listener, startup and shutdown."""
import json
import os
import selectors
import signal
import socket
import subprocess
import time
from contextlib import contextmanager


@contextmanager
def worker_process(argv, binding, *, cwd, env, timeout=15):
    """Yield (port, ready message); close stdin and reap the worker on exit.

    The caller owns all gateway and MCP resources in the binding and must
    close them after this context exits. No credential is placed in argv.
    """
    if timeout <= 0:
        raise ValueError("timeout must be positive")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        proc = subprocess.Popen(
            [*argv, "--listener-fd", str(listener.fileno())], cwd=cwd, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            pass_fds=(listener.fileno(),), start_new_session=True,
        )
        try:
            proc.stdin.write((json.dumps(binding) + "\n").encode())
            proc.stdin.flush()
            deadline = time.monotonic() + timeout
            line = b""
            os.set_blocking(proc.stdout.fileno(), False)
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                while b"\n" not in line:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not selector.select(remaining):
                        raise TimeoutError("worker did not report readiness")
                    chunk = os.read(proc.stdout.fileno(), 8193 - len(line))
                    if not chunk:
                        raise RuntimeError("worker exited before readiness")
                    line += chunk
                    if len(line) > 8192:
                        raise ValueError("worker readiness message is too large")
            line = line.split(b"\n", 1)[0]
            try:
                ready = json.loads(line)
            except (ValueError, UnicodeError) as exc:
                raise RuntimeError("worker returned invalid readiness") from exc
            if not isinstance(ready, dict) or ready.get("state") != "ready":
                raise RuntimeError("worker did not become ready")
            yield port, ready
        finally:
            if proc.stdin:
                proc.stdin.close()
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait(timeout=2)
            if proc.stdout:
                proc.stdout.close()
