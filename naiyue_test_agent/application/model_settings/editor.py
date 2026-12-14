"""Read private model snapshots and apply one explicit edit in memory."""

from hashlib import sha256
import hmac
import json
import logging
import os
from pathlib import Path
import secrets

from naiyue_test_agent.storage.files import check_store_directory, open_store_readonly
from naiyue_test_agent.model_access.configuration import (
    ModelConfigError, decode_model_configuration, parse_model_configuration, validate_model_base_url,
)

logger = logging.getLogger(__name__)


class SettingsFailure(ValueError):
    def __init__(self, code, status=422, *, reason=None):
        super().__init__(code)
        self.status, self.reason = status, reason


def invalid(reason):
    return SettingsFailure('model_config_invalid', reason=reason)


def family(provider):
    kind = provider['kind']
    return 'openai' if kind == 'openai_compatible' else kind


def checked_parse(data):
    try:
        return parse_model_configuration(data)
    except ModelConfigError as error:
        raise invalid(error.reason or 'invalid_model_fields') from None
    except (TypeError, OverflowError, RecursionError):
        raise invalid('invalid_model_fields') from None


class ModelSettings:
    def __init__(self, path):
        self.path = Path(path).absolute()
        self._secret = secrets.token_bytes(32)

    def raw(self):
        try:
            check_store_directory(self.path.parent)
            try:
                fd = open_store_readonly(self.path)
            except FileNotFoundError:
                return None
            with os.fdopen(fd, 'rb') as stream:
                return stream.read()
        except (OSError, RuntimeError) as error:
            logger.warning('model_settings_read_failed error_type=%s', type(error).__name__)
            raise SettingsFailure('model_config_unreadable', 503) from None

    def revision(self, raw):
        return hmac.new(self._secret, b'0' if raw is None else b'1' + raw, sha256).hexdigest()

    def check_revision(self, expected, raw):
        if not hmac.compare_digest(expected, self.revision(raw)):
            raise SettingsFailure('model_config_conflict', 409)

    @staticmethod
    def encode(data):
        return (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode()

    def decode(self, raw):
        if raw is None:
            return None
        try:
            data = decode_model_configuration(raw.decode('utf-8'))
            checked_parse(data)
            # Reject lone surrogate escapes before any projection can serialize them.
            self.encode(data)
            return data
        except (ValueError, UnicodeError, OverflowError, RecursionError):
            raise SettingsFailure('model_config_invalid') from None

    def view(self, limit, *, raw=None, data=None):
        if data is None:
            raw = self.raw()
            data = self.decode(raw)
        view = dict(state='missing' if data is None else 'ready',
                    revision=self.revision(raw), default_model_id=None, providers=[], models=[])
        if data is not None:
            view['default_model_id'] = data['default_model_id']
            view['providers'] = [
                dict(id=identity, family=family(provider), base_url=provider.get('base_url'),
                     has_key='api_key' in provider)
                for identity, provider in data['providers'].items()
            ]
            view['models'] = [dict(id=identity, entry=entry) for identity, entry in data['models'].items()]
        if len(json.dumps(view, ensure_ascii=False, separators=(',', ':')).encode()) > limit:
            raise SettingsFailure('model_config_too_large', 503)
        return view

    def candidate(self, revision, change, *, target=None):
        raw = self.raw()
        self.check_revision(revision, raw)
        data = self.decode(raw)
        provider, model = change.provider, change.model
        if ((not provider and not model and target is None)
                or (change.make_default and not model)
                or (provider and (provider.op == 'create') != bool(model))
                or (provider and model and model.entry.get('provider_id') != provider.id)):
            raise invalid('invalid_change')
        if data is None:
            if not provider or not model or provider.op != 'create' or model.op != 'create':
                raise invalid('first_model_required')
            data = dict(schema_version=1, default_model_id=model.id, providers={}, models={})
        if provider:
            self._edit_provider(data, provider)
        if model:
            self._check_target(data['models'], model, 'model_id')
            data['models'][model.id] = model.entry
            if change.make_default:
                data['default_model_id'] = model.id
        if target is not None:
            entry = data['models'].get(target)
            if (entry is None or (model and model.id != target)
                    or (provider and entry.get('provider_id') != provider.id)):
                raise invalid('invalid_test_target')
        try:
            self.encode(data)
        except (ValueError, UnicodeError, RecursionError, OverflowError):
            raise invalid('invalid_model_fields') from None
        return data, checked_parse(data)

    @staticmethod
    def _check_target(entries, edit, prefix):
        if not edit.id.strip():
            raise invalid(prefix + '_invalid')
        existing = entries.get(edit.id)
        if edit.op == 'create' and existing is not None:
            raise invalid(prefix + '_conflict')
        if edit.op == 'update' and existing is None:
            raise invalid(prefix + '_missing')
        return existing

    def _edit_provider(self, data, edit):
        old = self._check_target(data['providers'], edit, 'provider_id')
        if old and family(old) != edit.family:
            raise invalid('provider_family_immutable')
        url = edit.base_url
        if url is not None:
            try:
                validate_model_base_url(url, 'provider.base_url', edit.family, strict=True)
            except ModelConfigError:
                raise invalid('provider_url_invalid') from None
            if not old or old.get('base_url') != url:
                url = url.rstrip('/')
        kind = 'openai_compatible' if edit.family == 'openai' and url else edit.family
        value = {'kind': kind}
        if url is not None:
            value['base_url'] = url
        key_provided = 'api_key' in edit.model_fields_set
        if kind == 'ollama':
            if key_provided or url is None:
                raise invalid('provider_key_forbidden' if key_provided else 'provider_url_invalid')
        elif not key_provided and old and old.get('base_url') == url:
            value['api_key'] = old['api_key']
        else:
            key = edit.api_key.get_secret_value().strip() if edit.api_key is not None else ''
            if not key or all(c in '*•' for c in key):
                raise invalid('provider_key_required')
            value['api_key'] = key
        if old and old['kind'] == 'openai_compatible' and kind == 'openai':
            if any(m['provider_id'] == edit.id and 'tool_stream' in m.get('request', {})
                   for m in data['models'].values()):
                raise invalid('shared_tool_stream_conflict')
        data['providers'][edit.id] = value
