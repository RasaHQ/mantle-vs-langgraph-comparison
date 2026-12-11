"""Own a CrewAI policy subprocess and its ordered JSON exchanges."""

import asyncio
from contextlib import asynccontextmanager
import json
import os
import signal


class PolicyProcess:
    def __init__(self, process, timeout, require_receipt=False):
        self.process = process
        self.timeout = timeout
        self.lock = asyncio.Lock()
        self.closed = False
        self.failed = False
        self.require_receipt = require_receipt
        self.receipt = None

    async def exchange(self, request):
        async with self.lock:
            if self.closed or self.failed or self.process.returncode is not None:
                raise RuntimeError("Policy process is not running")
            payload = json.dumps(request, allow_nan=False, separators=(",", ":")).encode() + b"\n"
            if len(payload) > 1048576:
                raise ValueError("Policy request is too large")
            try:
                self.process.stdin.write(payload)
                await asyncio.wait_for(self.process.stdin.drain(), self.timeout)
                line = await asyncio.wait_for(self.process.stdout.readline(), self.timeout)
                if not line or not line.endswith(b"\n") or len(line) > 1048576:
                    raise RuntimeError("Policy process returned an invalid record")
                try:
                    result = json.loads(line)
                except (ValueError, UnicodeError) as error:
                    raise RuntimeError("Policy process returned invalid JSON") from error
                if not isinstance(result, dict):
                    raise RuntimeError("Policy process returned a non-object record")
            except BaseException:
                # A late response cannot safely be matched to a later request.
                self.failed = True
                raise
            return result

    async def close(self):
        async with self.lock:
            if self.closed:
                return
            self.closed = True
            self.process.stdin.close()
            try:
                await self.process.stdin.wait_closed()
                if self.require_receipt:
                    line = await asyncio.wait_for(self.process.stdout.readline(), self.timeout)
                    try:
                        receipt = json.loads(line)
                    except (ValueError, UnicodeError) as error:
                        raise RuntimeError("Policy process returned an invalid shutdown receipt") from error
                    if not isinstance(receipt, dict) or receipt.get("state") != "stopped":
                        raise RuntimeError("Policy process did not report shutdown")
                    self.receipt = receipt
                code = await asyncio.wait_for(self.process.wait(), self.timeout)
            except BaseException:
                if self.process.returncode is None:
                    os.killpg(self.process.pid, signal.SIGTERM)
                    try:
                        await asyncio.wait_for(self.process.wait(), 2)
                    except asyncio.TimeoutError:
                        os.killpg(self.process.pid, signal.SIGKILL)
                        await self.process.wait()
                raise
            if code != 0:
                raise RuntimeError(f"Policy process exited with status {code}")


@asynccontextmanager
async def policy_process(argv, *, cwd, env, timeout=15, require_receipt=False, stderr=None):
    if timeout <= 0:
        raise ValueError("Expected a positive timeout")
    process = await asyncio.create_subprocess_exec(
        *argv, cwd=cwd, env=env, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL if stderr is None else stderr,
        start_new_session=True, limit=1048577,
    )
    owner = PolicyProcess(process, timeout, require_receipt)
    try:
        yield owner
    finally:
        await owner.close()
