"""Run the LiveKit native fixture with a clean environment and no provider keys."""

import json
import os
from pathlib import Path
import subprocess

EXPECTED = {
    "bill_inquiry_happy_path", "order_status_happy_path", "wrong_order_item_focus",
    "damaged_card_happy_path", "esim_then_physical_change_mind",
}


def exercise(root: Path):
    python = root / ".venv-livekit" / "bin" / "python"
    if not python.is_file() or not os.access(python, os.X_OK):
        raise RuntimeError("LiveKit fixture needs ./setup.sh --adapters")
    env = {
        "PATH": str(python.parent) + os.pathsep + "/usr/bin:/bin",
        "PYTHONPATH": os.pathsep.join((str(root), str(root / "agents" / "langgraph_native"))),
        "PYTHONDONTWRITEBYTECODE": "1",
        "LITELLM_LOCAL_MODEL_COST_MAP": "True",
        "TMPDIR": str(python.parent.parent),
        "XDG_CACHE_HOME": str(python.parent.parent),
    }
    try:
        result = subprocess.run(
            [str(python), "-B", str(root / "harness" / "livekit_fixture_worker.py")], cwd=root, env=env,
            capture_output=True, text=True, timeout=180, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("LiveKit fixture timed out") from exc
    if result.returncode:
        raise RuntimeError("LiveKit fixture failed; no live run was started")
    try:
        receipt = json.loads(result.stdout)
        samples = receipt["samples"]
        names = [sample["scenario"] for sample in samples]
        if (receipt["profile"] != "livekit" or receipt["provider_calls"] != 0
                or len(names) != len(EXPECTED) or set(names) != EXPECTED
                or any(type(s["requests"]) is not int or s["requests"] < 1 for s in samples)):
            raise ValueError("unexpected fixture receipt")
    except (ValueError, TypeError, KeyError) as exc:
        raise RuntimeError("LiveKit fixture returned an invalid receipt") from exc
    return {"sample_count": len(samples), "provider_calls": 0}
