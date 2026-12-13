"""Check that admission and registration precede the evaluator."""

from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, mock

from . import evaluate


class AdmissionTest(IsolatedAsyncioTestCase):
    async def test_unavailable_registration_cannot_reserve_or_stage_an_attempt(self):
        with TemporaryDirectory() as directory:
            output = Path(directory).resolve() / "attempt"
            admit = mock.Mock()
            with mock.patch.object(evaluate, "_registered_scorer", side_effect=ValueError("registration")):
                with self.assertRaisesRegex(ValueError, "registration"):
                    await evaluate.evaluate_langchain_attempt("bill_inquiry_happy_path", 1, output, admit=admit)
            admit.assert_not_called()
            self.assertFalse(output.exists())

    async def test_refused_admission_cannot_stage_or_start_the_evaluator(self):
        with TemporaryDirectory() as directory:
            output = Path(directory).resolve() / "attempt"
            admit = mock.Mock(side_effect=PermissionError("not released"))
            with (mock.patch.object(evaluate, "_registered_scorer", return_value=nullcontext()),
                  mock.patch.object(evaluate, "_evaluate") as scorer):
                with self.assertRaisesRegex(PermissionError, "not released"):
                    await evaluate.evaluate_langchain_attempt("bill_inquiry_happy_path", 1, output, admit=admit)
            admit.assert_called_once_with(
                "bill_inquiry_happy_path", 1, evaluate.frozen_scenario("bill_inquiry_happy_path").digest,
            )
            scorer.assert_not_called()
            self.assertFalse(output.exists())
