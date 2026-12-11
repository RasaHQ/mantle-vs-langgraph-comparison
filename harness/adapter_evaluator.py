"""Connect a native worker to the existing stock evaluator entry point."""
from pathlib import Path
from urllib.parse import urlsplit


async def evaluate_native(framework, project, server_url, timestamp, runs, *,
                          register=None, evaluate=None):
    """Run the stock evaluator with scoped tracker registration for one engine."""
    if framework not in {'agno', 'crewai', 'deepagents', 'langchain', 'livekit', 'pipecat', 'strands'}:
        raise ValueError('Unsupported native framework')
    if not isinstance(runs, int) or isinstance(runs, bool) or not 1 <= runs <= 3:
        raise ValueError('Expected one to three runs per scenario')
    project = Path(project)
    if not project.is_dir() or not (project / 'eval' / 'conftest.yml').is_file():
        raise ValueError('Expected a staged evaluator project')
    try:
        url = urlsplit(server_url)
        valid_url = (url.scheme == 'http' and url.hostname == '127.0.0.1' and url.port
                     and url.netloc == f'127.0.0.1:{url.port}' and not url.path
                     and not url.query and not url.fragment)
    except ValueError:
        valid_url = False
    if not valid_url:
        raise ValueError('Expected a loopback worker URL')
    if register is None:
        from engine_registration import native_engine_registration
        register = native_engine_registration
    if evaluate is None:
        from run import evaluate
    from run import Setup
    setup = Setup(framework, framework, 'none', 30, 30, 600, 15)
    with register(framework):
        await evaluate(setup, project, server_url, timestamp, runs)
