"""Register the shared tracker vocabulary for native comparison engines."""

from contextlib import contextmanager
from hashlib import sha256
from importlib import metadata
from pathlib import Path


NATIVE_ENGINES = frozenset({
    "agno", "crewai", "deepagents", "langchain", "livekit", "pipecat", "strands",
})
RASA_PRO_VERSION = "3.22.0.dev20261124122026"


@contextmanager
def native_engine_registration(engine):
    """Use within one evaluator process for one tracker-compatible engine."""
    if engine not in NATIVE_ENGINES:
        raise ValueError("Unsupported native engine")
    if metadata.version("rasa-pro") != RASA_PRO_VERSION:
        raise ValueError("Native engine registration requires the pinned Rasa Pro evaluator")

    from rasa.builder.copilot.mcp_server.tools import assertion_engine, evaluate_agent, llm_judge
    from rasa.e2e_test import assertions
    from rasa.shared.engine_version import MANTLE_ENGINE_VERSION

    modules = (
        (assertions, "1789ecf8089db9548492cc54e4d9ee6ecc655aa469e47e7f394c26c7974929b3"),
        (evaluate_agent, "565c9009b7ee68d2957626c3f07ace38a8e255cbc5928b9971b647de59c99459"),
        (assertion_engine, "29425f26b0e873b02cab1a198ac070403b209edb4d336548a72ce38e35b2535d"),
        (llm_judge, "5291233f56e5142bcfb6e112ca5d6d5a55a6b54ff75168425bc8d18a0ffffc87"),
    )
    for module, expected in modules:
        if sha256(Path(module.__file__).read_bytes()).hexdigest() != expected:
            raise ValueError(f"Unexpected evaluator module: {module.__name__}")

    verify = assertions.assertion_keys_rejected_by_engine
    judge = llm_judge.run_llm_as_a_judge
    if (evaluate_agent.assertion_keys_rejected_by_engine is not verify
            or evaluate_agent.run_llm_as_a_judge is not judge
            or evaluate_agent.evaluate_assertions is not assertion_engine.evaluate_assertions):
        raise ValueError("Native engine registration requires the original evaluator bindings")

    def tracker_vocabulary(reported_engine):
        # Tracker events use the same vocabulary as the reference engines.
        # The server, evaluator and artifacts retain the actual engine label.
        return MANTLE_ENGINE_VERSION if reported_engine == engine else reported_engine

    def registered_assertion_keys(reported_engine, goals):
        return verify(tracker_vocabulary(reported_engine), goals)

    async def registered_judge(*args, **kwargs):
        if kwargs.get("engine_version") == engine:
            kwargs["engine_version"] = MANTLE_ENGINE_VERSION
        return await judge(*args, **kwargs)

    evaluate_agent.assertion_keys_rejected_by_engine = registered_assertion_keys
    evaluate_agent.run_llm_as_a_judge = registered_judge
    try:
        yield
    finally:
        evaluate_agent.run_llm_as_a_judge = judge
        evaluate_agent.assertion_keys_rejected_by_engine = verify
