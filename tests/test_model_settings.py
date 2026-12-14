import pytest

from naiyue_test_agent.application.model_settings.editor import ModelSettings, SettingsFailure
from naiyue_test_agent.contracts.model_settings import Change


def first():
    return Change.model_validate({
        'provider': {'op': 'create', 'id': '团队', 'family': 'anthropic',
                     'base_url': 'https://gateway.example.invalid/anthropic', 'api_key': 'fixture-private'},
        'model': {'op': 'create', 'id': 'test.v1', 'entry': {'provider_id': '团队', 'model': 'remote'}},
    })


def test_candidate_and_readback_are_redacted_and_versioned(tmp_path):
    path = tmp_path / 'models.json'
    settings = ModelSettings(path)
    view = settings.view(8192)
    assert view['state'] == 'missing'
    data, _ = settings.candidate(view['revision'], first())
    assert not path.exists()
    path.write_bytes(settings.encode(data))
    saved = settings.view(8192)
    assert saved['providers'][0]['has_key'] is True
    assert 'fixture-private' not in repr(saved)
    assert saved['default_model_id'] == 'test.v1'
    with pytest.raises(SettingsFailure, match='model_config_conflict'):
        settings.candidate(view['revision'], first())
    changed = Change.model_validate({'provider': {
        'op': 'update', 'id': '团队', 'family': 'anthropic', 'base_url': None}})
    with pytest.raises(SettingsFailure) as error:
        settings.candidate(saved['revision'], changed)
    assert error.value.reason == 'provider_key_required'


def test_invalid_existing_file_is_never_treated_as_missing(tmp_path):
    path = tmp_path / 'models.json'
    path.write_bytes(b'')
    with pytest.raises(SettingsFailure, match='model_config_invalid'):
        ModelSettings(path).view(8192)


@pytest.mark.parametrize('url', [
    'http://gateway.example.invalid', 'https://gateway.example.invalid/api?',
    'https://gateway.example.invalid/a/../b', 'https://user@gateway.example.invalid',
    'https://gateway.example.invalid/a\\b', 'https://gateway.example.invalid/a\nb',
])
def test_new_anthropic_address_cannot_bypass_validation_by_editing_file(tmp_path, url):
    from naiyue_test_agent.model_access.configuration import ModelConfigError, parse_model_configuration

    settings = ModelSettings(tmp_path / 'models.json')
    data, _ = settings.candidate(settings.revision(None), first())
    data['providers']['团队']['base_url'] = url
    with pytest.raises(ModelConfigError, match='base_url'):
        parse_model_configuration(data)


def test_new_root_is_normalized_without_rewriting_an_existing_root(tmp_path):
    settings = ModelSettings(tmp_path / 'models.json')
    draft = first()
    draft.provider.base_url += '//'
    legacy = draft.provider.base_url
    data, _ = settings.candidate(settings.revision(None), draft)
    assert data['providers']['团队']['base_url'] == legacy.rstrip('/')
    data['providers']['团队']['base_url'] = legacy
    raw = settings.encode(data)
    settings.path.write_bytes(raw)
    update = Change(provider=draft.provider.model_copy(update={'op': 'update'}))
    edited, _ = settings.candidate(settings.revision(raw), update)
    assert edited['providers']['团队']['base_url'] == legacy


def test_legacy_kinds_round_trip_with_explicit_and_absent_fields(tmp_path):
    settings = ModelSettings(tmp_path / 'models.json')
    providers = {
        'native': {'kind': 'openai', 'api_key': 'fixture-native'},
        'gateway': {'kind': 'openai_compatible', 'api_key': 'fixture-gateway', 'base_url': 'https://example.invalid/v1'},
        'messages': {'kind': 'anthropic', 'api_key': 'fixture-messages'},
        'local': {'kind': 'ollama', 'base_url': 'http://127.0.0.1:11434'},
    }
    models = {
        '主模型': {'provider_id': 'native', 'model': 'actual-native', 'api': 'responses'},
        '共享': {'provider_id': 'gateway', 'model': 'actual-gateway', 'api': 'chat_completions',
                 'request': {'sdk_max_retries': 0, 'tool_stream': False, 'prompt_cache': {'retention': '24h'}},
                 'profile': {'prompt_cache': {'protocol': 'openai', 'retentions': ['24h']}, 'image_inputs': False},
                 'thinking': {'default_level': 'medium', 'supported_levels': ['low', 'high']}},
        '消息': {'provider_id': 'messages', 'model': 'actual-messages'},
        '离线': {'provider_id': 'local', 'model': 'actual-local'},
    }
    original = dict(schema_version=1, default_model_id='主模型', providers=providers, models=models)
    raw = settings.encode(original)
    settings.path.write_bytes(raw)
    view = settings.view(8192)
    assert [row['family'] for row in view['providers']] == ['openai', 'openai', 'anthropic', 'ollama']
    assert [row['entry'] for row in view['models']] == list(models.values())
    assert 'fixture-' not in repr(view)
    assert settings.path.read_bytes() == raw

    changed = Change.model_validate({'model': {'op': 'update', 'id': '共享',
                                              'entry': {**models['共享'], 'model': 'new-gateway'}}})
    data, _ = settings.candidate(view['revision'], changed)
    assert list(data['models']) == list(models)
    assert list(data['providers']) == list(providers)
    models['共享']['model'] = 'new-gateway'
    assert data == original
    assert settings.path.read_bytes() == raw


def test_stage_write_failure_leaves_original_and_removes_temporary_file(tmp_path, monkeypatch, caplog):
    import errno
    from naiyue_test_agent.application.model_settings import local_file

    path = tmp_path / 'models.json'
    path.write_bytes(b'original')
    def full(_):
        raise OSError(errno.ENOSPC, 'fixture disk full')

    with monkeypatch.context() as patch:
        patch.setattr(local_file.os, 'fsync', full)
        with pytest.raises(SettingsFailure, match='model_config_write_failed'):
            local_file.stage(path, b'replacement')

    assert path.read_bytes() == b'original'
    assert list(tmp_path.iterdir()) == [path]
    assert 'model_settings_stage_failed' in caplog.text


def test_stage_refuses_readonly_existing_config(tmp_path):
    import stat
    from naiyue_test_agent.application.model_settings import local_file

    path = tmp_path / 'models.json'
    path.write_bytes(b'original')
    path.chmod(stat.S_IRUSR)
    try:
        with pytest.raises(SettingsFailure, match='model_config_write_failed'):
            local_file.stage(path, b'replacement')
        assert path.read_bytes() == b'original'
        assert list(tmp_path.iterdir()) == [path]
    finally:
        path.chmod(stat.S_IRUSR | stat.S_IWUSR)
