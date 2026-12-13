"""Route the pinned Rasa simulator and judges through the comparison meter."""

from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from importlib import import_module
import inspect
from urllib.parse import urlsplit

MODEL = "gpt-5.1"
OPENAI_QUALIFIED_MODEL = f"openai/{MODEL}"
ROLE = ContextVar("comparison_evaluator_role")


def route(address, capability, construction_key=None):
    parsed = urlsplit(address)
    if (parsed.scheme, parsed.hostname, parsed.path) != ("http", "127.0.0.1", "/v1"):
        raise ValueError("Evaluator requires its owned numeric loopback gateway")
    if not parsed.port or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Evaluator gateway origin is ambiguous")
    if not isinstance(capability, str) or len(capability) < 24:
        raise ValueError("Evaluator requires the gateway capability")

    def bounded_kwargs(args, kwargs):
        if args or kwargs.get("model") not in (MODEL, OPENAI_QUALIFIED_MODEL):
            raise ValueError("Unexpected model on the metered evaluator origin")
        destinations = (kwargs.get("api_base"), kwargs.get("base_url"))
        if (any(origin not in (None, address) for origin in destinations)
                or kwargs.get("api_key") not in (None, capability, construction_key)
                or kwargs.get("custom_llm_provider") not in (None, "openai") or kwargs.get("router") is not None):
            raise ValueError("The evaluator supplied its own provider routing")
        arguments = {key: value for key, value in kwargs.items() if key not in {"base_url", "router"}}
        # The pinned Rasa client qualifies its LiteLLM input with the provider.
        # The owned OpenAI gateway receives the same model without that prefix.
        return {**arguments, "model": MODEL, "api_base": address, "api_key": capability,
                "custom_llm_provider": "openai", "num_retries": 0}

    return bounded_kwargs


class RoleClient:
    """Attribute transport calls to the client the original evaluator invoked."""

    def __init__(self, client, role):
        self._client = client
        self._role = role

    def __getattr__(self, name):
        method = getattr(self._client, name)
        if not callable(method):
            return method

        if inspect.isasyncgenfunction(method):
            @wraps(method)
            async def stream(*args, **kwargs):
                source = method(*args, **kwargs)
                try:
                    while True:
                        token = ROLE.set(self._role)
                        try:
                            item = await anext(source)
                        except StopAsyncIteration:
                            return
                        finally:
                            ROLE.reset(token)
                        yield item
                finally:
                    token = ROLE.set(self._role)
                    try:
                        await source.aclose()
                    finally:
                        ROLE.reset(token)
            return stream

        if inspect.iscoroutinefunction(method):
            @wraps(method)
            async def call_async(*args, **kwargs):
                token = ROLE.set(self._role)
                try:
                    return await method(*args, **kwargs)
                finally:
                    ROLE.reset(token)
            return call_async

        @wraps(method)
        def call(*args, **kwargs):
            token = ROLE.set(self._role)
            try:
                return method(*args, **kwargs)
            finally:
                ROLE.reset(token)
        return call


@contextmanager
def metered_evaluator(simulator, judge, binding):
    """Keep the registered clients and optionally bind the roles separately."""
    if type(simulator) is not type(judge) or type(simulator).__name__ != "OpenAILLMClient":
        raise ValueError("Unexpected reference simulator or judge client")
    module = import_module(type(simulator).__mro__[1].__module__)
    completion = module.completion
    acompletion = module.acompletion
    if isinstance(binding, dict):
        if set(binding) != {"simulator", "judge"} or binding["simulator"] == binding["judge"]:
            raise ValueError("Expected distinct simulator and judge bindings")
        routes = {role: route(*address) for role, address in binding.items()}

        def bounded_kwargs(args, kwargs):
            role = ROLE.get(None)
            if role not in routes:
                raise ValueError("Unattributed evaluator transport call")
            return routes[role](args, kwargs)

        clients = RoleClient(simulator, "simulator"), RoleClient(judge, "judge")
    else:
        bounded_kwargs = route(*binding)
        clients = simulator, judge

    def routed(*args, **kwargs):
        return completion(**bounded_kwargs(args, kwargs))

    async def routed_async(*args, **kwargs):
        return await acompletion(**bounded_kwargs(args, kwargs))

    module.completion, module.acompletion = routed, routed_async
    try:
        yield clients
    finally:
        module.completion, module.acompletion = completion, acompletion
