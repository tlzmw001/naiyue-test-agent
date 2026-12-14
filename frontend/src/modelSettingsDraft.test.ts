import { expect, it } from 'vitest';
import { compatibleEntry, editModel, effectiveLevel, formLimits, formValidity, thinkingLevels } from './modelSettingsDraft';
import type { Entry, Snapshot } from './modelSettingsApi';

const advanced: Entry = {
  model: 'remote', provider_id: 'team', api: 'chat_completions',
  profile: { image_inputs: false, reasoning_output: 'reasoning_content', memory_output: 'text',
    prompt_cache: { protocol: 'openai', retentions: ['24h'] } },
  request: { sdk_max_retries: 0, tool_stream: false, stream_chunk_timeout_seconds: 0, prompt_cache: { retention: '24h' } },
  thinking: { supported_levels: ['minimal', 'high'], default_level: 'minimal' },
};

it('preserves raw config and explicitly removes incompatible settings only', () => {
  const draft = editModel({ id: 'main', entry: advanced });
  const responses = compatibleEntry(draft.entry, 'openai', true, 'responses');
  expect(responses.removed).toEqual(['推理输出扩展', '工具流式设置']);
  expect(responses.entry.request).toEqual({ sdk_max_retries: 0, stream_chunk_timeout_seconds: 0, prompt_cache: { retention: '24h' } });
  expect(responses.entry.profile?.image_inputs).toBe(false);
  expect(advanced.request?.tool_stream).toBe(false);
  const native = compatibleEntry(draft.entry, 'openai', false, 'chat_completions');
  expect(native.removed).toEqual(['工具流式设置']);
  const chat = compatibleEntry({ ...responses.entry, request: { reasoning_summary: 'auto' } }, 'openai', true, 'chat_completions');
  expect(chat.removed).toContain('推理摘要');
  expect(chat.entry.request?.reasoning_summary).toBeUndefined();
  const anthropic = compatibleEntry(draft.entry, 'anthropic', true);
  expect(anthropic.entry.profile).toEqual({ image_inputs: false, memory_output: 'text' });
  expect(anthropic.entry.thinking).toEqual({ supported_levels: ['high'], default_level: 'model_default' });
  const ollama = compatibleEntry(draft.entry, 'ollama', true);
  expect(ollama.entry.request).toEqual({});
  expect(ollama.entry.api).toBeUndefined();
  expect(thinkingLevels('ollama')).toEqual(['off', 'low', 'medium', 'high', 'max']);
});

it('keeps legacy thinking choices and computes the automatic limits from edited inputs', () => {
  expect(effectiveLevel({ default_level: 'medium', supported_levels: ['low', 'high'] })).toBe('high');
  const entry: Entry = { provider_id: 'p', model: 'm', context_window_tokens: 400, max_output_tokens: 100 };
  expect(formLimits(entry)).toEqual({ window: 400, output: 100, reserve: 100, keep: 100, summary: 80 });
  const snapshot: Snapshot = { revision: 'r', state: 'ready', default_model_id: 'm', models: [{ id: 'm', entry }],
    providers: [{ id: 'p', family: 'ollama', base_url: 'http://127.0.0.1:11434', has_key: false }] };
  const draft = editModel(snapshot.models[0]);
  expect(formValidity(draft, snapshot)).toBe('');
  draft.entry.compaction_summary_output_tokens = 101;
  expect(formValidity(draft, snapshot)).toContain('压缩摘要上限');
  expect(entry.compaction_summary_output_tokens).toBeUndefined();
});

it('requires a new key on a changed shared address and guards every linked tool stream setting', () => {
  const snapshot: Snapshot = { revision: 'r', state: 'ready', default_model_id: 'm', models: [{ id: 'm', entry: advanced }],
    providers: [{ id: 'team', family: 'openai', base_url: 'https://old.example.invalid', has_key: true }] };
  const provider = { id: 'team', family: 'openai' as const, url: 'https://new.example.invalid', key: '', replacing: false };
  expect(formValidity({ mode: 'provider', provider, target: 'm' }, snapshot)).toContain('API Key');
  expect(formValidity({ mode: 'provider', provider: { ...provider, url: '', key: 'fixture' }, target: 'm' }, snapshot)).toContain('工具流式');
  expect(formValidity({ mode: 'provider', provider: { ...provider, url: snapshot.providers[0].base_url! }, target: 'm' }, snapshot)).toBe('');
});
