"""Pipecat native frame pipeline with text output and no voice services."""

import asyncio
from copy import deepcopy


class Pipecat:
    def __init__(self, policy, model, schemas, call_tool, *, on_usage=None,
                 native_dispatch=None, response_ready=None, after_tool=None):
        from pipecat.adapters.schemas.function_schema import FunctionSchema
        from pipecat.adapters.schemas.tools_schema import ToolsSchema
        from pipecat.frames.frames import ErrorFrame, FunctionCallResultProperties, MetricsFrame
        from pipecat.metrics.metrics import LLMUsageMetricsData
        from pipecat.pipeline.pipeline import Pipeline
        from pipecat.pipeline.worker import PipelineParams, PipelineWorker
        from pipecat.processors.aggregators.llm_context import LLMContext
        from pipecat.processors.aggregators.llm_response_universal import LLMAssistantAggregator
        from pipecat.processors.frame_processor import FrameProcessor

        self.output = asyncio.Queue()
        self.failure = None
        self.call_ids = set()
        self.active_tools = set()
        self.native_dispatch = native_dispatch
        self.tool_schemas = ToolsSchema
        self.function_schema = FunctionSchema
        self.model = model
        self.after_tool = after_tool

        class Boundary(FrameProcessor):
            async def process_frame(_, frame, direction):
                await super().process_frame(frame, direction)
                if isinstance(frame, ErrorFrame):
                    self._fail("Pipecat pipeline reported a failed frame")
                if isinstance(frame, MetricsFrame) and on_usage is not None:
                    for item in frame.data:
                        if isinstance(item, LLMUsageMetricsData):
                            on_usage(item.value)
                await _.push_frame(frame, direction)

        async def handle_tool(params):
            call_id, name = params.tool_call_id, params.function_name
            if self.failure:
                return
            if not call_id or call_id in self.call_ids or name not in self.active_tools:
                self._fail("Unexpected native Pipecat function call")
                return
            self.call_ids.add(call_id)
            arguments = dict(params.arguments)
            try:
                if self.native_dispatch is None:
                    await params.result_callback(await call_tool(name, arguments))
                    return
                result, continue_turn = await self.native_dispatch(name, arguments, call_id)
                async def context_updated():
                    try:
                        self.after_tool(call_id, result, continue_turn)
                        if continue_turn:
                            await self._queue_context()
                        elif not self.failure:
                            self.output.put_nowait(None)
                    except Exception:
                        self._fail("Pipecat could not commit the native tool context")
                        raise

                await params.result_callback(result, properties=FunctionCallResultProperties(
                    run_llm=False, on_context_updated=context_updated,
                ))
            except Exception:
                self._fail("Pipecat native function failed")
                raise

        self.context = LLMContext(messages=[{"role": "system", "content": policy}])
        self.handle_tool = handle_tool
        self.registered = set()
        self.set_tools(schemas)
        assistant = LLMAssistantAggregator(self.context)

        @assistant.event_handler("on_assistant_turn_stopped")
        async def collect(_, message):
            if (message.content and not self.failure
                    and (response_ready is None or response_ready(message.content))):
                self.output.put_nowait(message.content)

        # Pipecat sends errors upstream and usage downstream.
        self.worker = PipelineWorker(
            Pipeline([Boundary(), model, Boundary(), assistant]),
            params=PipelineParams(enable_usage_metrics=on_usage is not None),
            app_resources=self, enable_rtvi=False, idle_timeout_secs=None,
        )
        self.runner_task = None
        self.closed = False

    def _fail(self, message):
        if self.failure is None:
            self.failure = RuntimeError(message)
            self.output.put_nowait(self.failure)

    def set_tools(self, schemas):
        class CanonicalSchema(self.function_schema):
            def __init__(self, name, description, parameters):
                super().__init__(name, description, parameters.get("properties", {}),
                                 parameters.get("required", []))
                self.parameters = parameters

            def to_default_dict(self):
                return {"name": self.name, "description": self.description,
                        "parameters": deepcopy(self.parameters)}

        native = []
        names = set()
        for schema in schemas:
            name = schema["name"]
            if name in names:
                raise ValueError("Duplicate Pipecat tool in the active catalog")
            names.add(name)
            parameters = deepcopy(schema["parameters"])
            native.append(CanonicalSchema(name, schema["description"], parameters))
            if name not in self.registered:
                self.model.register_function(
                    name, self.handle_tool, cancel_on_interruption=self.native_dispatch is not None,
                )
                self.registered.add(name)
        self.context.set_tools(self.tool_schemas(standard_tools=native))
        self.active_tools = names

    async def turn(self, text):
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Pipecat requires a text turn")
        self.context.add_message({"role": "user", "content": text})
        return await self.run_context()

    async def _queue_context(self):
        from pipecat.frames.frames import LLMContextFrame
        if not self.failure:
            await self.worker.queue_frame(LLMContextFrame(self.context))

    async def run_context(self):
        from pipecat.workers.runner import WorkerRunner

        if self.closed:
            raise ValueError("Pipecat worker is closed")
        if self.failure:
            raise self.failure
        if self.runner_task is None:
            runner = WorkerRunner(handle_sigint=False, handle_sigterm=False)
            await runner.add_workers(self.worker)
            self.runner_task = asyncio.create_task(runner.run())
        await self._queue_context()
        try:
            reply = await asyncio.wait_for(self.output.get(), timeout=30)
        except BaseException:
            self._fail("Pipecat turn stopped before completion")
            raise
        if isinstance(reply, Exception):
            raise reply
        return reply

    async def close(self):
        if self.closed:
            return
        self.closed = True
        if self.runner_task is not None:
            if self.failure:
                await self.worker.cancel()
            else:
                await self.worker.stop_when_done()
            await asyncio.wait_for(self.runner_task, timeout=5)
