"""Provider-free controls for the LiveKit dry-run subprocess boundary."""
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import livekit_fixture


class FixtureBoundaryTest(unittest.TestCase):
    def test_clears_credentials_and_rejects_invalid_receipts(self):
        root = Path('/test-checkout')
        good = json.dumps({
            'profile': 'livekit', 'provider_calls': 0,
            'samples': [{'scenario': name, 'requests': 1} for name in livekit_fixture.EXPECTED],
        })
        with patch('pathlib.Path.is_file', return_value=True), patch('os.access', return_value=True):
            with patch('subprocess.run', return_value=SimpleNamespace(returncode=0, stdout=good)) as child:
                self.assertEqual(livekit_fixture.exercise(root)['sample_count'], 5)
                env = child.call_args.kwargs['env']
                self.assertNotIn('OPENAI_API_KEY', env)
                self.assertEqual(env['LITELLM_LOCAL_MODEL_COST_MAP'], 'True')
                self.assertEqual(env['TMPDIR'], str(root / '.venv-livekit'))
            with patch('subprocess.run', return_value=SimpleNamespace(returncode=0, stdout='{}')):
                with self.assertRaises(RuntimeError):
                    livekit_fixture.exercise(root)

    def test_missing_environment_is_refused_before_starting_process(self):
        with patch('pathlib.Path.is_file', return_value=False), patch('subprocess.run') as child:
            with self.assertRaises(RuntimeError):
                livekit_fixture.exercise(Path('/test-checkout'))
            child.assert_not_called()


if __name__ == '__main__':
    unittest.main()
