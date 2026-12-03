"""A tag cannot publish until the complete tested platform matrix has succeeded."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('job', ['targets', 'frontend'])
def test_inline_python_runs_from_a_runner_script_outside_checkout(tmp_path, job):
    workflow = yaml.load((ROOT / '.github/workflows/ci.yml').read_text(), Loader=yaml.BaseLoader)
    code = next(step['run'] for step in workflow['jobs'][job]['steps']
                if step.get('shell') == 'python')
    workspace = tmp_path / 'checkout'
    for name in ('scripts/native_assets.py', 'scripts/release_artifacts.py',
                 'release/native-tools.json', 'naiyue_test_agent/__init__.py'):
        target = workspace / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    frontend = workspace / 'frontend'
    (frontend / 'dist/assets').mkdir(parents=True)
    (frontend / 'dist/index.html').write_text('<html></html>')
    (frontend / 'dist/assets/app.js').write_text('console.log("fixture")')
    (frontend / 'package-lock.json').write_text(json.dumps({'packages': {}}))
    runner = tmp_path / 'runner.py'
    runner.write_text(code)
    env = {key: value for key, value in os.environ.items() if not key.startswith('PYTHON')}
    env.update({'GITHUB_OUTPUT': str(tmp_path / 'outputs'), 'GITHUB_REF_TYPE': 'branch'})
    result = subprocess.run([sys.executable, str(runner)], cwd=workspace, env=env,
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    if job == 'targets':
        matrix = json.loads((tmp_path / 'outputs').read_text().removeprefix('matrix='))
        assert matrix['include'] == [
            {'target': 'macos-arm64', 'runner': 'macos-15'},
            {'target': 'linux-x86_64', 'runner': 'ubuntu-22.04'},
            {'target': 'linux-arm64', 'runner': 'ubuntu-24.04-arm'},
            {'target': 'windows-x86_64', 'runner': 'windows-2022'},
        ]
    else:
        assert (workspace / 'build/frontend-assets/web/index.html').read_text() == '<html></html>'


def test_publish_waits_for_shared_ci_and_uses_only_oidc():
    workflow = yaml.load((ROOT / '.github/workflows/publish.yml').read_text(), Loader=yaml.BaseLoader)
    assert workflow['on']['push']['tags'] == ['v*']
    checks = workflow['jobs']['checks']
    assert checks['uses'] == './.github/workflows/ci.yml'
    publish = workflow['jobs']['publish']
    assert publish['needs'] == ['checks']
    assert publish['environment']['name'] == 'pypi'
    assert publish['permissions'] == {'contents': 'read', 'id-token': 'write'}
    assert len(publish['steps']) == 2
    assert publish['steps'][-1]['uses'] == 'pypa/gh-action-pypi-publish@release/v1'
    assert publish['steps'][0]['with']['name'] == 'release-candidate'
    assert publish['steps'][-1]['with']['packages-dir'] == 'dist/wheels/'
    assert 'secrets.' not in json.dumps(publish)
    assert workflow['jobs']['published-install']['needs'] == ['checks', 'publish']


def test_ci_checks_source_tests_and_all_wheels_before_upload_gate():
    workflow = yaml.load((ROOT / '.github/workflows/ci.yml').read_text(), Loader=yaml.BaseLoader)
    assert 'workflow_call' in workflow['on']
    test_steps = json.dumps(workflow['jobs']['test']['steps'])
    assert 'python -m scripts.ci_shards' in test_steps
    assert '--count 2' in test_steps
    assert workflow['jobs']['test']['strategy']['matrix']['shard'] == ['0', '1']
    wheels = workflow['jobs']['wheels']
    wheel_steps = json.dumps(wheels['steps'])
    assert 'scripts.build_release' in wheel_steps and 'scripts.verify_wheel_install' in wheel_steps
    assert 'npm --prefix frontend test -- --run' in json.dumps(workflow['jobs']['frontend']['steps'])
    assert 'frontend' in workflow['jobs']['wheels']['needs']
    assert '--frontend-assets' in wheel_steps
    assert set(workflow['jobs']['complete']['needs']) == {'targets', 'test', 'wheels'}
    assert wheels['env']['RUN_AITEST'] == "${{ matrix.target == 'linux-x86_64' || matrix.target == 'windows-x86_64' }}"
    acceptance = next(step for step in wheels['steps'] if step.get('name') == 'Verify AITest log assertions')
    assert acceptance['if'] == "env.RUN_AITEST == 'true'"
    assert 'python -I -X utf8 -m pytest -q scripts/release_aitest_assertions.py' in acceptance['run']
    assert 'continue-on-error' not in wheels and 'continue-on-error' not in acceptance
    assert 'scripts.ci_release verify' in json.dumps(workflow['jobs']['complete']['steps'])


def test_reuse_only_skips_expensive_jobs_after_tag_resolver_and_checks_manifest():
    workflow = yaml.load((ROOT / '.github/workflows/ci.yml').read_text(), Loader=yaml.BaseLoader)
    jobs = workflow['jobs']
    reuse = next(s for s in jobs['targets']['steps'] if s.get('id') == 'reuse')
    assert reuse['if'] == "github.ref_type == 'tag'"
    assert reuse['run'] == 'python -m scripts.ci_release resolve'
    assert workflow['permissions']['actions'] == 'read'
    for job in ('test', 'frontend', 'wheels'):
        assert jobs[job]['if'] == "needs.targets.outputs.reuse_run_id == ''"
        assert 'targets' in jobs[job]['needs']
    gate = jobs['complete']
    assert "needs.targets.result == 'success'" in gate['if']
    assert "needs.test.result == 'success' && needs.wheels.result == 'success'" in gate['if']
    assert "needs.test.result == 'skipped' && needs.wheels.result == 'skipped'" in gate['if']
    downloads = [s for s in gate['steps'] if s.get('uses') == 'actions/download-artifact@v4']
    assert downloads[1]['with']['run-id'] == '${{ needs.targets.outputs.reuse_run_id }}'
    assert downloads[1]['with']['name'] == 'release-candidate'
    commands = [s.get('run', '') for s in gate['steps']]
    assert 'python -m scripts.ci_release create' in commands
    assert commands[-2] == 'python -m scripts.ci_release verify --run-id ${{ needs.targets.outputs.reuse_run_id || github.run_id }}'
    assert gate['steps'][-1]['with']['name'] == 'release-candidate'


def test_published_install_still_verifies_every_platform_against_public_pypi():
    workflow = yaml.load((ROOT / '.github/workflows/publish.yml').read_text(), Loader=yaml.BaseLoader)
    job = workflow['jobs']['published-install']
    assert job['strategy']['matrix'] == '${{ fromJSON(needs.checks.outputs.matrix) }}'
    step = next(s for s in job['steps'] if s.get('run', '').startswith('python -m scripts.ci_release install'))
    assert '--target ${{ matrix.target }}' in step['run']
    assert '--run-id ${{ needs.checks.outputs.candidate_run_id }}' in step['run']


def test_backend_ci_budget_allows_the_complete_suite_to_finish():
    workflow = yaml.load((ROOT / '.github/workflows/ci.yml').read_text(), Loader=yaml.BaseLoader)
    assert int(workflow['jobs']['test']['timeout-minutes']) >= 40


def test_backend_ci_installs_declared_cloud_dependencies_before_tests(tmp_path):
    workflow = yaml.load((ROOT / '.github/workflows/ci.yml').read_text(), Loader=yaml.BaseLoader)
    steps = workflow['jobs']['test']['steps']
    install = next(step for step in steps if 'pip' in step.get('run', '') and 'install' in step['run'])
    assert install.get('shell') == 'python'
    calls = []
    import tomllib
    from unittest.mock import patch
    with patch('subprocess.check_call', side_effect=calls.append):
        exec(install['run'], {'__name__': '__main__'})
    extras = tomllib.loads((ROOT / 'pyproject.toml').read_text())['project']['optional-dependencies']
    assert calls == [[sys.executable, '-m', 'pip', 'install', '-r', 'requirements.txt',
                      '-r', 'requirements-web.txt', *extras['cloud'], *extras['dev']]]
    assert steps.index(install) < next(i for i, step in enumerate(steps)
                                      if 'scripts.ci_shards' in step.get('run', ''))


def test_complete_release_rejects_missing_and_duplicate_targets(monkeypatch):
    from scripts import release_artifacts
    targets = json.loads((ROOT / 'release/native-tools.json').read_text())['targets']
    paths = [Path(name) for name in targets]
    monkeypatch.setattr(release_artifacts, 'inspect_wheel', lambda p: {
        'target': p.name, 'version': '0.1.0', 'application_sha256': 'same-source'})
    release_artifacts.inspect_release(paths, '0.1.0')
    with pytest.raises(ValueError, match='distinct platform wheels'):
        release_artifacts.inspect_release(paths[:-1], '0.1.0')
    with pytest.raises(ValueError, match='distinct platform wheels'):
        release_artifacts.inspect_release([*paths[:-1], paths[0]], '0.1.0')
    with pytest.raises(ValueError, match='version'):
        release_artifacts.inspect_release(paths, '0.2.0')


def test_complete_release_rejects_mixed_application_snapshots(monkeypatch):
    from scripts import release_artifacts
    targets = json.loads((ROOT / 'release/native-tools.json').read_text())['targets']
    monkeypatch.setattr(release_artifacts, 'inspect_wheel', lambda p: {
        'target': p.name, 'version': '0.1.0', 'application_sha256': p.name})
    with pytest.raises(ValueError, match='source'):
        release_artifacts.inspect_release([Path(name) for name in targets], '0.1.0')


def test_release_targets_and_native_assets_exclude_intel_macos():
    from scripts.native_assets import load_config
    config = load_config()
    targets = {'macos-arm64', 'linux-x86_64', 'linux-arm64', 'windows-x86_64'}
    assert set(config['targets']) == targets
    for tool in config['tools'].values():
        assert set(tool['assets']) == targets


def test_complete_release_rejects_extra_old_intel_wheel(monkeypatch):
    from scripts import release_artifacts
    paths = [Path(name) for name in ('macos-arm64', 'linux-x86_64', 'linux-arm64', 'windows-x86_64')]
    monkeypatch.setattr(release_artifacts, 'inspect_wheel', lambda p: {
        'target': p.name, 'version': '0.1.0', 'application_sha256': 'same-source'})
    release_artifacts.inspect_release(paths, '0.1.0')
    with pytest.raises(ValueError, match='distinct platform wheels'):
        release_artifacts.inspect_release([*paths, Path('macos-x86_64')], '0.1.0')
