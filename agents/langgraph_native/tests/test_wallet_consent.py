"""Only a plain choice of wallet may skip the yes/no classification.

Before this fix, provision_digital_wallet's override_answer returned "yes" for
any reply that named Apple Pay or Google Pay, so "No, I don't want it in Apple
Pay or Google Pay" was taken as consent and the card was added to Apple Pay.
"""

import asyncio
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage

from langgraph_native import tooling
from langgraph_native.consent import classify
from langgraph_native.tools import card_replace

# Replies that name a wallet but are not a plain choice of it.
NOT_A_CHOICE = [
    "No, I don't want it in Apple Pay or Google Pay.",
    "No thanks, no Apple Pay.",
    "I don't use Google Pay.",
    "Not Apple Pay, thanks.",
    "nope, skip google pay",
    "I'd rather not add it to Apple Pay.",
    "I'd prefer to keep using my physical card instead of Apple Pay",
    "Does Apple Pay cost anything?",
    "Is Google Pay safe",
    "Maybe later for Apple Pay",
    "Only the physical card, I never use Google Pay",
]
# Plain choices of a wallet.
CHOICES = [
    "Apple Pay, please.",
    "Add it to Google Pay.",
    "Yes, Apple Pay.",
    "google pay",
    "I'd like Apple Pay",
    "Yes please, put it in Google Pay",
]


class NoModel:
    """A model that must not be called: the reply is decided without it."""

    async def ainvoke(self, messages):
        raise AssertionError("the model was called")


class RecordingModel:
    """The yes/no classifier's model: records each call and answers *word*."""

    def __init__(self, word):
        self.word, self.calls = word, []

    async def ainvoke(self, messages):
        self.calls.append(messages[-1].content)
        return AIMessage(content=self.word)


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


def confirm(monkeypatch, spec, reply, model):
    """Runs the agent's confirmation step for the wallet offer on *reply*."""
    monkeypatch.setattr(tooling, "interrupt_value", lambda question: reply)
    runtime = SimpleNamespace(config={"configurable": {"chat_model": model}}, state={})
    arguments = {"card_id": "", "wallet_provider": None}
    kind, _, _ = asyncio.run(tooling._confirm(spec, runtime, {}, arguments))
    return kind


@pytest.mark.parametrize("text", NOT_A_CHOICE)
def test_a_reply_that_is_not_a_plain_choice_does_not_skip_classification(text):
    assert card_replace.wallet_answer(text) is None


@pytest.mark.parametrize("text", CHOICES)
def test_a_plain_choice_of_wallet_is_yes(text):
    assert card_replace.wallet_answer(text) == "yes"


@pytest.mark.parametrize("text", NOT_A_CHOICE)
def test_the_agent_does_not_take_a_reply_that_names_a_wallet_as_yes(
    monkeypatch, text
):
    assert wallet_spec(monkeypatch).override_answer(text) is None


@pytest.mark.parametrize("text", NOT_A_CHOICE)
def test_the_confirmation_step_classifies_a_reply_that_is_not_a_choice(
    monkeypatch, text
):
    spec = wallet_spec(monkeypatch)
    model = RecordingModel("other")
    kind = confirm(monkeypatch, spec, text, model)
    assert kind != "yes"
    # A reply starting with "No" is decided without the model; any other goes to it.
    assert model.calls == ([] if kind == "no" else [text])


@pytest.mark.parametrize("text", CHOICES)
def test_the_confirmation_step_takes_a_plain_choice_as_yes_without_the_model(
    monkeypatch, text
):
    assert confirm(monkeypatch, wallet_spec(monkeypatch), text, NoModel()) == "yes"


def test_the_reported_refusal_is_classified_as_no_without_a_model_call():
    text = "No, I don't want it in Apple Pay or Google Pay"
    assert card_replace.wallet_answer(text) is None
    assert asyncio.run(classify(text, NoModel(), "Add it to Apple Pay?")) == "no"
