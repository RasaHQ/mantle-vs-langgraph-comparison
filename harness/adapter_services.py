"""Supervise the native worker's scoped services for an admitted cohort.

The caller supplies a durable admission implementation, credential loader,
result writer and the evaluator process. This module does not approve spend.
"""
from contextlib import ExitStack
import secrets

from adapter_lifecycle import run_worker_evaluation
from adapter_mcp import mock_mcp
from provider_gateway import provider_gateway


async def run_admitted_cohort(framework, *, admission, credential_loader,
                              rasa_python, log_path, worker_argv, worker_env,
                              root, project, timestamp, runs, scratch,
                              tokenizer_cache, max_conversations, record_shutdown,
                              evaluate, gateway=provider_gateway, mcp=mock_mcp,
                              runner=run_worker_evaluation):
    """Reserve a cohort before loading credentials; settle after services stop.

    ``admission`` must persist reservations and expose reserve(),
    admit_request(role, path, payload), and finish(success). Failed or unknown
    units remain the admission implementation's responsibility. Callers must
    separately bind the evaluator's simulator and judge to the same admission.
    """
    if admission.reserve() is not True:
        raise PermissionError('Cohort reservation was not granted')
    success = False
    try:
        api_key = credential_loader()
        if not isinstance(api_key, str) or not api_key:
            raise ValueError('Provider credential is unavailable')
        capabilities = {role: secrets.token_hex(24) for role in ('agent', 'retrieval', 'mcp')}
        with ExitStack() as stack:
            ports = {
                role: stack.enter_context(gateway(capabilities[role], api_key, role=role,
                                                  admit=admission.admit_request))
                for role in ('agent', 'retrieval')
            }
            ports['mcp'] = stack.enter_context(mcp(rasa_python, capabilities['mcp'], log_path=log_path))
            routes = {role: (ports[role], capabilities[role]) for role in ports}
            await runner(framework, worker_argv=worker_argv, worker_env=worker_env,
                         root=root, project=project, timestamp=timestamp, runs=runs,
                         routes=routes, scratch=scratch, tokenizer_cache=tokenizer_cache,
                         max_conversations=max_conversations, record_shutdown=record_shutdown,
                         evaluate=evaluate)
        success = True
    finally:
        admission.finish(success)
