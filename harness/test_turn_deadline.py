"""Every adapter's evaluator transport cancels a turn that outlives its reply deadline.

The stock evaluator waits 30 s for a reply and then resends the turn. Before
13 December a turn that ran longer was never cancelled: it kept calling the
model, the resend queued behind it, and its spend went unrecorded. Each
transport now cancels the turn at TURN_DEADLINE_S, fails the conversation with
TurnDeadlineExceeded, and fails the resend at once.
"""
import asyncio
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
TRANSPORTS = {
    name: ROOT / 'agents' / name / 'evaluator_transport.py'
    for name in ('agno', 'deepagents', 'langchain', 'livekit', 'pipecat', 'strands')
}
TRANSPORTS['crewai'] = ROOT / 'agents' / 'crewai' / 'transport.py'


def load(name, path):
    spec = importlib.util.spec_from_file_location(f'turn_deadline_{name}', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class HangingWorker:
    """A worker whose turn never answers, like a looping agent."""

    observes_replies = False

    def __init__(self):
        self.calls = 0
        self.cancelled = asyncio.Event()

    async def start(self):
        return ['Hi! How can I help you today?']

    async def turn(self, text):
        self.calls += 1
        try:
            await asyncio.Event().wait()
        finally:
            self.cancelled.set()


class TurnDeadlineTest(unittest.TestCase):
    def test_every_transport_cancels_a_late_turn_and_fails_its_resend_at_once(self):
        for name, path in TRANSPORTS.items():
            with self.subTest(transport=name):
                module = load(name, path)
                self.assertTrue(0 < module.TURN_DEADLINE_S < 30)
                self.assertTrue(issubclass(module.TurnDeadlineExceeded, TimeoutError))

                async def run():
                    worker = HangingWorker()
                    args = (worker, 'sim-test') if name == 'livekit' else (worker,)
                    conversation = module.Conversation(*args)
                    conversation.turn_deadline_s = 0.2
                    self.assertEqual(await conversation.turn('/session_start', 'rest'),
                                     ['Hi! How can I help you today?'])
                    loop = asyncio.get_running_loop()
                    began = loop.time()
                    with self.assertRaisesRegex(module.TurnDeadlineExceeded, r'0\.2 s reply deadline'):
                        await conversation.turn('Lock my card now!', 'rest')
                    self.assertLess(loop.time() - began, 1.5)
                    self.assertTrue(worker.cancelled.is_set())
                    began = loop.time()
                    with self.assertRaisesRegex(ValueError, 'failed on an earlier turn'):
                        await conversation.turn('Lock my card now!', 'rest')
                    self.assertLess(loop.time() - began, 0.1)
                    self.assertEqual(worker.calls, 1)

                asyncio.run(run())

    def test_the_app_passes_its_deadline_to_each_conversation(self):
        for name, path in TRANSPORTS.items():
            with self.subTest(transport=name):
                source = path.read_text(encoding='utf-8')
                self.assertIn('turn_deadline_s=TURN_DEADLINE_S):', source)
                self.assertEqual(source.count('conversation.turn_deadline_s = turn_deadline_s'), 1)


if __name__ == '__main__':
    unittest.main()
