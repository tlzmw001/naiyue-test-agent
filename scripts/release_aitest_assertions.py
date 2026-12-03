"""Cross-platform installed Agent tool smoke for AITest deferred log assertions."""

import asyncio
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest

from naiyue_test_agent.tools.aitest_kit import create_aitest_kit_tool
from naiyue_test_agent.tools.settings import AITestSettings, EnvironmentSettings


PROJECT = Path(__file__).resolve().parents[1]
sys.path.append(str(PROJECT))  # Test helpers also import local release scripts.
sys.path.insert(0, str(PROJECT / 'tests'))
from runtime_context_helpers import ExecutionRoot, RunIdentity, typed_context
from tool_feedback_helpers import invoke_tool_feedback


source = Path(os.environ['NYT_AITEST_ACCEPTANCE_ROOT']).resolve()
fixture_path = source / 'tests/log_assertions/test_run_integration.py'
fixture_spec = importlib.util.spec_from_file_location('aitest_upstream_acceptance', fixture_path)
upstream = importlib.util.module_from_spec(fixture_spec)
fixture_spec.loader.exec_module(upstream)
service = upstream.service


@pytest.fixture
def invoke_installed_tool(monkeypatch):
    profile = json.loads((PROJECT / 'release/cloud-test-toolchain.json').read_text(encoding='utf-8'))['aitest_kit']
    assert importlib.metadata.version('aitest-kit') == profile['version']
    import naiyue_test_agent
    if os.environ.get('CI'):
        assert not Path(naiyue_test_agent.__file__).resolve().is_relative_to(PROJECT / 'naiyue_test_agent')

    def invoke(workspace, env, *args):
        environment = EnvironmentSettings(values={key: value for key, value in env.items()
                                                   if key.startswith('AITEST_LOG_')})
        if sys.platform == 'linux':
            from naiyue_test_agent.cloud_runner.kernel import runner_tools
            runner_environment = environment.model_copy(update={'path_prepend': [str(Path(sys.executable).parent)]})
            tool = next(item for item in runner_tools(workspace, runner_environment) if item.tool.name == 'aitest_kit')
        else:
            tool = create_aitest_kit_tool(settings=AITestSettings(executable=sys.executable, environment=environment,
                prefix_args=['-I', '-X', 'utf8', '-m', 'aitest_kit.cli']))
        context = typed_context(identity=RunIdentity(execution_root=ExecutionRoot(workspace.resolve()), session_id=None))
        result = asyncio.run(invoke_tool_feedback(tool, {'args': list(args), 'timeout': 90},
            call_id='kit', context=context, permission_mode='BypassApprovals'))
        exit_code = re.search(r'exit_code=(\d+);', result.content)
        assert exit_code, result.content
        code = int(exit_code[1])
        assert result.status == ('success' if code == 0 else 'error')
        return subprocess.CompletedProcess(args, code, result.content, '')

    monkeypatch.setattr(upstream, 'invoke', invoke)


@pytest.mark.parametrize('perf_timeout', [False, True])
def test_multisource_deferred_assertions(tmp_path, service, invoke_installed_tool, perf_timeout):
    # The pinned grouped fixture also reopens one abandoned log claim after a
    # successful run and asserts that neither business requests nor cleanup replay.
    upstream.test_grouped_cli_dispatch_and_case_cleanup(tmp_path, service, perf_timeout)


def test_partitioned_pagination_and_resume(tmp_path, service, invoke_installed_tool):
    upstream.test_packaged_multiple_requests_and_pages(tmp_path, service, partitioned=True)
