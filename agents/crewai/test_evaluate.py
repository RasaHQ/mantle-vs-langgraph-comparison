"""Check the frozen attempt selection, admission and evaluator receipt."""

from contextlib import asynccontextmanager, nullcontext
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from .evaluate import REGISTRATION_COMMIT, evaluate_crewai_attempt
from .reference_inputs import reference_scenarios


class CrewAIEvaluationTest(unittest.IsolatedAsyncioTestCase):
    async def test_all_registered_attempts_use_admission_and_keep_identity(self):
        scenarios = reference_scenarios()
        self.assertEqual(len(scenarios), 31)
        admitted = []

        def client_route(simulator, judge):
            return nullcontext((simulator, judge))

        @asynccontextmanager
        async def admission(scenario, attempt, digest):
            self.assertEqual(digest, scenarios[scenario].digest)
            admitted.append((scenario, attempt))
            yield 7200, client_route

        async def evaluate(setup, output, server, timestamp, runs, *, client_route):
            self.assertIs(client_route, route)
            self.assertEqual((setup.engine, server, runs), ("crewai", "http://127.0.0.1:7200", 1))
            slug, _ = admitted[-1]
            artifact = output / "eval" / "results" / timestamp / slug / "run_1.json"
            artifact.parent.mkdir(parents=True)
            artifact.write_text(json.dumps({"scenario_slug": slug, "run_index": 1}))

        route = client_route
        with (
            TemporaryDirectory() as scratch,
            patch("agents.crewai.evaluate.native_engine_registration", side_effect=nullcontext),
            patch("agents.crewai.evaluate._evaluate", side_effect=evaluate),
        ):
            for slug in scenarios:
                for attempt in (1, 2, 3):
                    output = Path(scratch).resolve() / slug / str(attempt)
                    output.parent.mkdir(exist_ok=True)
                    result = await evaluate_crewai_attempt(slug, attempt, output, open_admitted_lane=admission)
                    receipt = json.loads((output / "attempt.json").read_bytes())
                    self.assertEqual(receipt["attempt"], attempt)
                    self.assertEqual(receipt["assertion_registration_commit"], REGISTRATION_COMMIT)
                    self.assertEqual(output / receipt["artifact"], result / slug / "run_1.json")

        self.assertEqual(len(set(admitted)), 93)

    async def test_denial_never_stages_or_calls_evaluator(self):
        @asynccontextmanager
        async def admission(*args):
            raise PermissionError("No release or shared atomic reservation")
            yield

        with (
            TemporaryDirectory() as scratch,
            patch("agents.crewai.evaluate.native_engine_registration", side_effect=nullcontext),
            patch("agents.crewai.evaluate._evaluate") as evaluate,
        ):
            output = Path(scratch).resolve() / "attempt"
            with self.assertRaises(PermissionError):
                await evaluate_crewai_attempt("bill_inquiry_happy_path", 1, output, open_admitted_lane=admission)
            self.assertFalse(output.exists())
            evaluate.assert_not_called()
