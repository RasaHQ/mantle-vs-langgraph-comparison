"""Run consent-aware reference operations with a native conversation boundary."""

import json
from typing import Any

from langchain.tools import ToolRuntime
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.types import Command

from langgraph_native import events
from langgraph_native.consent import Answer, classify, is_yes
from langgraph_native.events import Event
from langgraph_native.flows.block_sim import _tracker, sim
from langgraph_native.flows.resume import _TASKS
from langgraph_native.responses import Utterance, default_responses
from langgraph_native.tooling import (
    CONTINUE, SUPERVISOR, ToolSpec, _Tool, _error_message, _handoff,
    _not_answered, _result, _succeeded, speak,
)
from langgraph_native.tools import Memory


def make_tool(spec: ToolSpec) -> BaseTool:
    """Returns a tool that runs *spec* and writes its memory and events."""

    async def run(runtime: ToolRuntime, **kwargs: Any) -> Command:
        memory: Memory = runtime.state.get("memory") or {}
        arguments = spec.args_schema.model_validate(kwargs).model_dump()
        # The question and the answer come before the tool's own event, so the
        # tracker shows the customer agreeing before the action ran.
        consent: list[Event] = []
        said: list[Event] = []
        if spec.confirm and (spec.confirm_when is None or spec.confirm_when(memory)):
            answer, consent, text = await _confirm(spec, runtime, memory, arguments)
            if answer == "yes" and spec.use_answer:
                arguments = spec.use_answer(arguments, text)
            if answer == "other":
                return _not_answered(runtime, spec, consent, text)
            if answer == "no":
                denial = default_responses().render(Utterance(name=spec.denial or ""))
                speak(denial)
                said.append(events.bot(denial))
                declined = spec.on_decline(memory, arguments) if spec.on_decline else {}
                return _result(
                    runtime,
                    spec,
                    {"ok": False, "error": "customer_declined"},
                    declined,
                    said,
                    is_error=True,
                    error_message="customer_declined",
                    lead_events=consent,
                )
        outcome = spec.run(memory, arguments)
        for utterance in outcome.say:
            text = default_responses().render(utterance)
            speak(text)
            said.append(events.bot(text))
        if spec.goto and _succeeded(outcome.result):
            return _handoff(
                runtime,
                json.dumps(outcome.result),
                spec.goto,
                memory=outcome.memory,
                extra_events=said,
                lead_events=consent,
                tool=(spec, outcome.result, arguments, False, None),
                complete=spec.skill_id if spec.completes else None,
            )
        return _result(
            runtime,
            spec,
            outcome.result,
            outcome.memory,
            said,
            is_error=not _succeeded(outcome.result),
            error_message=_error_message(outcome.result),
            arguments=arguments,
            lead_events=consent,
        )

    return _Tool.from_function(
        coroutine=run,
        name=spec.name,
        description=spec.description,
        args_schema=spec.args_schema,
    )


async def _confirm(
    spec: ToolSpec,
    runtime: ToolRuntime,
    memory: Memory,
    arguments: dict[str, Any],
) -> tuple[Answer, list[Event], str]:
    values = spec.confirm_values(memory, arguments) if spec.confirm_values else {}
    question = default_responses().render(
        Utterance(name=spec.confirm or "", values=values)
    )
    # The question is spoken by the service when the run pauses. Recording it
    # here would speak it twice, because this function restarts on resume.
    ask = runtime.config["configurable"]["ask_customer"]
    answer = str(ask(question))
    kind = spec.override_answer(answer) if spec.override_answer else None
    if kind is None:
        kind = await classify(
            answer, runtime.config["configurable"]["chat_model"], question
        )
    channel = runtime.state.get("channel") or "rest"
    return kind, [events.bot(question), events.user(answer, channel)], answer


async def block_ask(state: dict, config: RunnableConfig) -> dict:
    question = default_responses().render(Utterance(name="utter_ask_block_sim"))
    ask = config["configurable"]["ask_customer"]
    answer = ask(question)
    kind = await classify(str(answer), config["configurable"]["chat_model"], question)
    channel = state.get("channel") or "rest"
    if kind == "other":
        # Neither yes nor no: nothing is recorded, and the SIM agent answers.
        return {
            "block_unanswered": True,
            "events": [events.bot(question), events.user(str(answer), channel)],
        }
    wants = kind == "yes"
    before = state.get("memory") or {}
    outcome = sim.record_block_consent(before, wants)
    return {
        "block_unanswered": False,
        "memory": outcome.memory,
        "events": [
            events.bot(question),
            events.user(str(answer), channel),
            *_tracker(
                before, outcome, "record_block_consent", {"wants_to_block": wants}
            ),
        ],
    }


async def offer_resume(state: dict, config: RunnableConfig) -> Command:
    """Asks whether to continue the most recent paused task, or drop it."""
    paused = list(state.get("paused") or [])
    if not paused:
        return Command(goto=SUPERVISOR, update={"active": None})
    skill_id = paused[-1]
    question = default_responses().render(
        Utterance(
            name="utter_continue_interrupted",
            values={"task": _TASKS.get(skill_id, "what we were doing")},
        )
    )
    ask = config["configurable"]["ask_customer"]
    answer = ask(question)
    agreed = await is_yes(str(answer), config["configurable"]["chat_model"])
    channel = state.get("channel") or "rest"
    remaining = paused[:-1]
    tracker = [
        events.skill_activated(CONTINUE),
        events.skill_completed(CONTINUE),
        events.bot(question),
        events.user(str(answer), channel),
    ]
    update: dict = {"paused": remaining, "events": tracker, "active": None}
    if agreed:
        return Command(goto=skill_id, update=update)
    started = dict(state.get("started") or {})
    started[skill_id] = False
    tracker.append(events.skill_cancelled(skill_id))
    update["started"] = started
    return Command(goto=CONTINUE if remaining else SUPERVISOR, update=update)
