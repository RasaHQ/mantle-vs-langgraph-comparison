from contextlib import nullcontext
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from .evaluate import evaluate_agno_attempt
from .reference_inputs import reference_scenarios


class AgnoEvaluationTest(unittest.IsolatedAsyncioTestCase):
    async def test_admission_precedes_shared_evaluator_and_keeps_attempt_identity(self):
        scenario = "bill_inquiry_happy_path"
        identity = reference_scenarios()[scenario]
        admitted = []
        route = lambda simulator, judge: nullcontext((simulator, judge))

        def admit(slug, attempt, digest):
            admitted.append((slug, attempt, digest))
            return 6100, route

        async def evaluate(setup, output, origin, timestamp, runs, *, client_route):
            self.assertEqual(admitted, [(scenario, 2, identity.digest)])
            self.assertEqual((setup.engine, origin, runs), ("agno", "http://127.0.0.1:6100", 1))
            self.assertIs(client_route, route)
            artifact = output / "eval" / "results" / timestamp / scenario / "run_1.json"
            artifact.parent.mkdir(parents=True)
            artifact.write_text(json.dumps({"scenario_slug": scenario, "run_index": 1}))

        with TemporaryDirectory() as scratch, patch("agents.agno.evaluate._evaluate", evaluate):
            output = Path(scratch).resolve() / "attempt"
            result = await evaluate_agno_attempt(
                scenario, 2, output, admit=admit, register_assertions=lambda _: nullcontext(),
            )
            receipt = json.loads((output / "attempt.json").read_bytes())
            self.assertEqual(receipt["attempt"], 2)
            self.assertEqual(output / receipt["artifact"], result / scenario / "run_1.json")

    async def test_unregistered_attempt_refuses_before_admission(self):
        def unreachable(*_):
            self.fail("An unknown attempt reached the runtime")

        with self.assertRaisesRegex(ValueError, "attempt ordinal"):
            await evaluate_agno_attempt(
                "bill_inquiry_happy_path", 4, Path("/fixture"),
                admit=unreachable, register_assertions=unreachable,
            )
