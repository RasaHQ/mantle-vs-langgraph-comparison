"""A refusal that names a wallet must not add the card to that wallet.

Before this fix, provision_digital_wallet's override_answer returned "yes" for
any reply that named Apple Pay or Google Pay, so "No, I don't want it in Apple
Pay or Google Pay" was taken as consent and the card was added to Apple Pay.
"""

import asyncio

import pytest

from langgraph_native.consent import classify
from langgraph_native.tools import card_replace

REFUSALS = [
    "No, I don't want it in Apple Pay or Google Pay.",
    "No thanks, no Apple Pay.",
    "I don't use Google Pay.",
    "Not Apple Pay, thanks.",
    "nope, skip google pay",
    "I'd rather not add it to Apple Pay.",
]
ACCEPTANCES = [
    "Apple Pay, please.",
    "Add it to Google Pay.",
    "Yes, Apple Pay.",
    "google pay",
]


class NoModel:
    """A model that must not be called: the reply is decided without it."""

    async def ainvoke(self, messages):
        raise AssertionError("the model was called")


@pytest.mark.parametrize("text", REFUSALS)
def test_a_refusal_that_names_a_wallet_is_not_consent(text):
    assert card_replace.wallet_answer(text) is None


@pytest.mark.parametrize("text", ACCEPTANCES)
def test_naming_a_wallet_without_declining_is_consent(text):
    assert card_replace.wallet_answer(text) == "yes"


def test_the_reported_refusal_is_classified_as_no_without_a_model_call():
    text = "No, I don't want it in Apple Pay or Google Pay"
    assert card_replace.wallet_answer(text) is None
    assert asyncio.run(classify(text, NoModel(), "Add it to Apple Pay?")) == "no"


def wallet_spec(monkeypatch):
    """The provision_digital_wallet tool spec exactly as the agent builds it."""
    from langgraph_native import specialists

    specs = []
    def capture(spec):
        specs.append(spec)
        return spec

    monkeypatch.setattr(specialists, "make_tool", capture)
    monkeypatch.setattr(specialists, "_agent", lambda *args, **kwargs: None)
    specialists.build_specialists(None, None, [])
    (spec,) = [spec for spec in specs if spec.name == "provision_digital_wallet"]
    return spec


@pytest.mark.parametrize("text", REFUSALS)
def test_the_agent_does_not_take_a_refusal_that_names_a_wallet_as_yes(
    monkeypatch, text
):
    assert wallet_spec(monkeypatch).override_answer(text) is None


@pytest.mark.parametrize("text", ACCEPTANCES)
def test_the_agent_still_takes_a_named_wallet_as_yes(monkeypatch, text):
    assert wallet_spec(monkeypatch).override_answer(text) == "yes"
