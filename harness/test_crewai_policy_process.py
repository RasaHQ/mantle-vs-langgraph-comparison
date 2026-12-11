import asyncio
import os
from pathlib import Path
import sys
import unittest

from crewai_policy_process import policy_process

ROOT = str(Path(__file__).resolve().parents[1])
ECHO = 'import json,sys\nfor line in sys.stdin:\n print(json.dumps({"request":json.loads(line)}),flush=True)'


class PolicyProcessTests(unittest.IsolatedAsyncioTestCase):
    async def test_exchanges_are_ordered_and_process_stops(self):
        async with policy_process([sys.executable, '-c', ECHO], cwd=ROOT, env=dict(os.environ)) as child:
            replies = await asyncio.gather(*(child.exchange({'number': i}) for i in range(3)))
            self.assertEqual(replies, [{'request': {'number': i}} for i in range(3)])
            process = child.process
        self.assertEqual(process.returncode, 0)
        with self.assertRaises(RuntimeError):
            await child.exchange({})

    async def test_invalid_response_and_failed_exit_are_rejected(self):
        script = 'import sys\nsys.stdin.readline()\nprint("not-json",flush=True)\nsys.exit(3)'
        with self.assertRaises(RuntimeError):
            async with policy_process([sys.executable, '-c', script], cwd=ROOT, env=dict(os.environ)) as child:
                with self.assertRaises(RuntimeError):
                    await child.exchange({})

    async def test_timeout_prevents_reusing_a_desynchronised_stream(self):
        script = 'import sys,time\nsys.stdin.readline()\ntime.sleep(.15)'
        async with policy_process([sys.executable, '-c', script], cwd=ROOT, env=dict(os.environ), timeout=.1) as child:
            with self.assertRaises(asyncio.TimeoutError):
                await child.exchange({})
            with self.assertRaises(RuntimeError):
                await child.exchange({})

    async def test_shutdown_receipt_is_checked(self):
        script = 'import json,sys\nfor line in sys.stdin: print(json.dumps({"state":"ready"}),flush=True)\nprint(json.dumps({"state":"stopped","conversations":1}),flush=True)'
        async with policy_process([sys.executable, '-c', script], cwd=ROOT,
                                  env=dict(os.environ), require_receipt=True) as child:
            self.assertEqual(await child.exchange({}), {'state': 'ready'})
        self.assertEqual(child.receipt, {'state': 'stopped', 'conversations': 1})


if __name__ == '__main__':
    unittest.main()
