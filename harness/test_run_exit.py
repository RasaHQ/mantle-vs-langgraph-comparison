"""Offline tests: exit status after harness failures, and LangGraph server cleanup.

No key, no model call, no network: the evaluator, servers and results are faked.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

import adapter_live
import run


def write_summary(out_dir, *errored):
    out_dir.mkdir(parents=True, exist_ok=True)
    entries = [{'scenario_slug': f's{i}', 'runs_total': 1, 'runs_passed': 0, 'runs_errored': n}
               for i, n in enumerate(errored)]
    (out_dir / 'summary.json').write_text(json.dumps({'entries': entries}), encoding='utf-8')
    return out_dir


class HarnessFailureTests(unittest.TestCase):
    def test_counts_runs_errored_from_summary(self):
        with TemporaryDirectory() as tmp:
            self.assertEqual(run.harness_failures(write_summary(Path(tmp) / 'a', 0, 0)), 0)
            self.assertEqual(run.harness_failures(write_summary(Path(tmp) / 'b', 0, 1, 2)), 3)
            self.assertIsNone(run.harness_failures(Path(tmp) / 'missing'))

    def test_exit_status_names_each_failed_set(self):
        with TemporaryDirectory() as tmp:
            ok = write_summary(Path(tmp) / 'ok', 0)
            bad = write_summary(Path(tmp) / 'bad', 1)
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(run.harness_failure_exit([('mantle', ok)]), 0)
                self.assertEqual(run.harness_failure_exit([('mantle', ok), ('lg', bad)]), run.EXIT_HARNESS_FAILURE)
                self.assertEqual(run.harness_failure_exit([('lg-high', Path(tmp) / 'none')]), run.EXIT_HARNESS_FAILURE)
            text = err.getvalue()
            self.assertIn('lg: 1 conversation(s) failed for harness reasons', text)
            self.assertIn('lg-high: no summary.json', text)
            self.assertNotIn('mantle', text)

    def run_main(self, *errored):
        """Run harness/run.py main for one setup with a faked set; return its exit status."""
        with TemporaryDirectory() as tmp:
            def run_set(setup, runs, only, results_dir):
                return write_summary(Path(tmp) / setup.name, *errored)
            with mock.patch.object(run, 'prepare_environment'), \
                 mock.patch.object(run, 'run_set', run_set), \
                 mock.patch.object(run.subprocess, 'run'), \
                 mock.patch.object(sys, 'argv', ['run.py', 'lg', '--results-dir', tmp]), \
                 contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as caught:
                    run.main()
        return caught.exception.code

    def test_stock_run_exits_non_zero_after_a_harness_failure(self):
        self.assertEqual(self.run_main(0, 0), 0)
        self.assertEqual(self.run_main(0, 1), run.EXIT_HARNESS_FAILURE)

    def run_adapter_main(self, *errored):
        """Run harness/adapter_live.py main for Deep Agents with a faked evaluator; return its exit status."""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            python = root / '.venv-deepagents' / 'bin' / 'python'
            python.parent.mkdir(parents=True)
            python.write_text('')

            async def execute(framework, *, project, timestamp, **_):
                write_summary(project / 'eval' / 'results' / timestamp, *errored)
                return [{'state': 'stopped'}]

            with mock.patch.multiple(adapter_live, REPO=root, prepare_environment=mock.DEFAULT,
                                     route_harness_logs=mock.DEFAULT, stage=mock.DEFAULT, execute=execute,
                                     cohort_size=mock.Mock(return_value=1), git_commit=mock.Mock(return_value='fixture')), \
                 mock.patch.dict(os.environ, {'OPENAI_API_KEY': 'synthetic'}), \
                 mock.patch.object(sys, 'argv', ['adapter_live.py', 'deepagents', '--smoke',
                                                 '--results-dir', str(root / 'results')]), \
                 contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as caught:
                    adapter_live.main()
            self.assertTrue(any((root / 'results' / 'deepagents').rglob('summary.json')))
        return caught.exception.code

    def test_adapter_run_exits_non_zero_after_a_harness_failure(self):
        self.assertEqual(self.run_adapter_main(0), 0)
        self.assertEqual(self.run_adapter_main(1), run.EXIT_HARNESS_FAILURE)


class LangGraphCleanupTests(unittest.TestCase):
    def test_server_is_stopped_when_the_index_build_fails(self):
        started = []

        def start(cmd, cwd, log_path, env=None):
            log_path.write_text('Knowledge index unavailable: fixture\n', encoding='utf-8')
            proc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],
                                    start_new_session=True)
            started.append(proc)
            return proc

        with TemporaryDirectory() as tmp, \
             mock.patch.object(run, 'LANGGRAPH_PYTHON', Path(sys.executable)), \
             mock.patch.object(run, 'start', start), \
             mock.patch.object(run, 'wait_until'):
            try:
                with self.assertRaisesRegex(RuntimeError, 'knowledge index failed to build; stopped the server'):
                    run.start_langgraph(run.SETUPS['lg'], Path(tmp), Path(tmp))
                self.assertEqual(len(started), 1)
                self.assertIsNotNone(started[0].poll(), 'the LangGraph server is still running')
            finally:
                for proc in started:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()


if __name__ == '__main__':
    unittest.main()
