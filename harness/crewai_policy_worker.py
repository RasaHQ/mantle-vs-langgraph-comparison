"""Serve shared CrewAI policy operations in the LangGraph environment."""
import asyncio
from contextlib import AsyncExitStack, redirect_stdout
import json
import os
import sys

from harness.crewai_policy_dispatch import PolicyDispatcher


async def main():
    output = sys.stdout

    def emit(value):
        print(json.dumps(value, allow_nan=False), file=output, flush=True)

    with redirect_stdout(sys.stderr):
        raw = await asyncio.to_thread(sys.stdin.buffer.readline, 1048577)
        if not raw.endswith(b'\n') or len(raw) > 1048576:
            raise ValueError('Expected a bounded policy configuration')
        binding = json.loads(raw)
        from agents.deepagents.server import restrict_sockets
        restrict_sockets({('127.0.0.1', binding[role]['port']) for role in ('agent', 'retrieval', 'mcp')})
        os.environ['LITELLM_LOCAL_MODEL_COST_MAP'] = 'True'
        os.environ['TIKTOKEN_CACHE_DIR'] = binding['tokenizer_cache']
        import httpx
        from openai import AsyncOpenAI
        from langchain_openai import ChatOpenAI
        from agents.crewai.policy_bridge import ReferencePolicyRPC
        from agents.shared_policy import ReferencePolicy
        from langgraph_native.config import DATA_DIR, load_config
        from langgraph_native.knowledge import KnowledgeIndex, load_chunks
        from langgraph_native.service import _bill_tools
        from langgraph_native.usage import Generation, UsageLedger

        def origin(role):
            return f"http://127.0.0.1:{binding[role]['port']}"

        def capability(role):
            return binding[role]['capability']

        config = load_config().model_copy(update={
            'mcp_server_url': origin('mcp') + '/mcp/', 'mcp_token': capability('mcp'),
        })
        ledger = UsageLedger()
        missing_usage = set()
        async with AsyncExitStack() as stack:
            transport = await stack.enter_async_context(httpx.AsyncClient(trust_env=False, follow_redirects=False))
            retrieval = await stack.enter_async_context(AsyncOpenAI(
                api_key=capability('retrieval'), base_url=origin('retrieval') + '/v1',
                max_retries=0, timeout=30, http_client=transport,
            ))
            classifier = ChatOpenAI(model=config.model, reasoning_effort='none',
                                    api_key=capability('agent'), base_url=origin('agent') + '/v1',
                                    max_retries=0, timeout=30)
            await stack.enter_async_context(classifier.root_async_client)

            class Retrieval:
                async def embed_query(self, sender, text):
                    result = await retrieval.embeddings.create(model=config.embedding_model, input=[text])
                    item, = result.data
                    if item.index != 0 or result.usage.prompt_tokens <= 0:
                        raise ValueError('Invalid retrieval result')
                    ledger.record(sender, Generation(call_type='knowledge_embedding', model=config.embedding_model,
                                                     prompt=result.usage.prompt_tokens))
                    return item.embedding

            tools = await _bill_tools(config)
            if not any(tool.name == 'get_current_bill' for tool in tools):
                raise RuntimeError('The billing MCP tool is unavailable')
            chunks = load_chunks(DATA_DIR / 'references')
            result = await retrieval.embeddings.create(model=config.embedding_model, input=[chunk.text for chunk in chunks])
            if [item.index for item in result.data] != list(range(len(chunks))):
                raise ValueError('Incomplete reference embeddings')
            knowledge = KnowledgeIndex(Retrieval(), chunks, [item.embedding for item in result.data])

            def factory(sender):
                class Classifier:
                    async def ainvoke(self, messages):
                        response = await classifier.ainvoke(messages)
                        usage = response.usage_metadata
                        if not usage:
                            raise ValueError('Classifier response lacks usage')
                        ledger.record(sender, Generation(
                            call_type='consent_classification', model=config.model,
                            prompt=usage['input_tokens'], completion=usage['output_tokens'],
                            cached=(usage.get('input_token_details') or {}).get('cache_read', 0)))
                        return response

                def policy(sender_id, observe, note):
                    return ReferencePolicy(sender_id, config, knowledge, tools, Classifier(), observe, note=note)
                return ReferencePolicyRPC(policy, sender)

            def record_agent(sender, records):
                for record in records:
                    usage = record.get('usage') if isinstance(record, dict) else None
                    if not usage:
                        missing_usage.add(sender)
                        continue
                    ledger.record(sender, Generation(
                        call_type='agent_chat', model=config.model,
                        prompt=usage['prompt_tokens'], completion=usage['completion_tokens'],
                        cached=(usage.get('prompt_tokens_details') or {}).get('cached_tokens', 0)))

            def usage_payload(sender):
                payload = ledger.payload(sender)
                if sender in missing_usage:
                    payload.update(cost=None, cost_status='partial', unknown_agent_usage=True)
                return payload

            dispatcher = PolicyDispatcher(factory, usage_payload, max_conversations=binding['max_conversations'],
                                          record_agent=record_agent)
            emit({'state': 'ready'})
            try:
                while True:
                    line = await asyncio.to_thread(sys.stdin.buffer.readline, 1048577)
                    if not line:
                        break
                    if not line.endswith(b'\n') or len(line) > 1048576:
                        raise ValueError('Invalid policy request')
                    emit(await dispatcher.dispatch(json.loads(line)))
            finally:
                await dispatcher.close()
            emit({'state': 'stopped', 'conversations': len(dispatcher.sessions)})


if __name__ == '__main__':
    asyncio.run(main())
