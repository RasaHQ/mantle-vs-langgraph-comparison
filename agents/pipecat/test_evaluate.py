"""Verify attempt validation and admission without starting an evaluator."""

import asyncio

import pytest

from agents.pipecat.evaluate import evaluate_pipecat_attempt
from agents.pipecat.reference_inputs import reference_scenarios


def test_registers_all_stock_attempt_inputs():
    assert len(reference_scenarios()) == 31


def test_refused_admission_leaves_no_output(tmp_path):
    output = tmp_path.resolve() / "result"
    attempts = []

    def refuse(scenario, ordinal, digest):
        attempts.append((scenario, ordinal, digest))
        raise PermissionError("No explicit release")

    with pytest.raises(PermissionError):
        asyncio.run(evaluate_pipecat_attempt("order_status_happy_path", 3, output, admit=refuse))
    assert attempts == [("order_status_happy_path", 3, reference_scenarios()["order_status_happy_path"].digest)]
    assert not output.exists()


def test_unregistered_ordinal_precedes_admission(tmp_path):
    def unexpected_admission(*_):
        pytest.fail("Unregistered attempt reached admission")

    with pytest.raises(ValueError, match="attempt ordinal"):
        asyncio.run(evaluate_pipecat_attempt("order_status_happy_path", 4,
                                           tmp_path.resolve() / "result", admit=unexpected_admission))
