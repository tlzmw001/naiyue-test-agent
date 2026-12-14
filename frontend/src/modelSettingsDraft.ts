import type { Entry, Family, Model, Provider, Snapshot } from './modelSettingsApi';

export const families = { openai: 'OpenAI', anthropic: 'Anthropic', ollama: 'Ollama' };
export const allLevels = ['off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'];
export const levelLabels: Record<string, string> = { off: '关闭', minimal: '极低', low: '低', medium: '中', high: '高', xhigh: '极高', max: '最高' };
export const cacheRetentions: Record<string, string[]> = { openai: ['in_memory', '24h'], openai_options: ['30m'], anthropic: ['5m', '1h'] };
export const protocolLabel = (family?: Family, api?: Entry['api']) =>
  family === 'anthropic' ? 'Messages' : family === 'ollama' ? 'Ollama' :
    api === 'responses' ? 'Responses' : api === 'chat_completions' ? 'Chat Completions' : '请选择协议';
export function thinkingLevels(family?: Family) {
  return allLevels.filter(level => family === 'anthropic' ? level !== 'minimal' :
    family === 'ollama' ? ['off', 'low', 'medium', 'high', 'max'].includes(level) : family === 'openai');
}
export function effectiveLevel(thinking: NonNullable<Entry['thinking']>) {
  const { default_level, supported_levels } = thinking;
  if (default_level === 'model_default' || supported_levels.includes(default_level)) return default_level;
  const index = allLevels.indexOf(default_level);
  return [...allLevels.slice(index + 1), ...allLevels.slice(0, index).reverse()].find(level => supported_levels.includes(level));
}

export type ProviderDraft = Omit<Provider, 'has_key' | 'base_url'> & { url: string; key: string; replacing: boolean };
export type ModelDraft = { mode: 'model'; id: string; existing: boolean; idEdited: boolean; entry: Entry; makeDefault: boolean; provider?: ProviderDraft };
export type ConnectionDraft = { mode: 'provider'; provider: ProviderDraft; target: string };
export type Draft = ModelDraft | ConnectionDraft;
export const newProvider = (): ProviderDraft => ({ id: '', family: 'openai', url: '', key: '', replacing: true });
export function editModel(model: Model): ModelDraft {
  return { mode: 'model', id: model.id, existing: true, idEdited: true, entry: structuredClone(model.entry), makeDefault: false };
}
export function newModel(): ModelDraft {
  return { mode: 'model', existing: false, idEdited: false, id: '', entry: { provider_id: '', model: '' }, makeDefault: false, provider: newProvider() };
}
export function editProvider(provider: Provider): ProviderDraft {
  return { id: provider.id, family: provider.family, url: provider.base_url ?? '', key: '', replacing: false };
}

export function compatibleEntry(entry: Entry, family: Family, custom: boolean, api?: Entry['api']) {
  const next = structuredClone(entry);
  const removed: string[] = [];
  function remove<T extends object>(group: T | undefined, key: keyof T, label: string) {
    if (group && key in group) { delete group[key]; removed.push(label); }
  }
  if (family !== 'openai') {
    remove(next, 'api', 'OpenAI 接口协议');
    remove(next.request, 'stream_chunk_timeout_seconds', '流式分块超时');
  } else if (api) next.api = api;
  else delete next.api;
  if (family !== 'openai' || api !== 'chat_completions') remove(next.profile, 'reasoning_output', '推理输出扩展');
  if (family !== 'openai' || api !== 'chat_completions' || !custom) remove(next.request, 'tool_stream', '工具流式设置');
  if (family !== 'openai' || api !== 'responses') remove(next.request, 'reasoning_summary', '推理摘要');
  if (family === 'ollama') remove(next.request, 'sdk_max_retries', 'SDK 重试次数');
  const cache = next.profile?.prompt_cache;
  if (cache && (family === 'ollama' || (cache.protocol === 'anthropic') !== (family === 'anthropic'))) {
    remove(next.profile, 'prompt_cache', '提示缓存能力');
    remove(next.request, 'prompt_cache', '提示缓存时长覆盖');
  } else if (family === 'ollama') remove(next.profile, 'prompt_cache', '提示缓存声明');
  if (next.thinking) {
    const valid = thinkingLevels(family);
    const dropped = next.thinking.supported_levels.filter(level => !valid.includes(level));
    const selected = next.thinking.supported_levels.filter(level => valid.includes(level));
    if (dropped.length) removed.push('推理档位 ' + dropped.join('、'));
    if (!selected.length) {
      if (next.thinking.default_level !== 'model_default') removed.push('默认推理档位');
      delete next.thinking;
    } else {
      if (!valid.includes(next.thinking.default_level) && next.thinking.default_level !== 'model_default') {
        removed.push('默认推理档位');
        next.thinking.default_level = 'model_default';
      }
      next.thinking.supported_levels = selected;
    }
  }
  return { entry: next, removed };
}

export function formLimits(entry: Entry) {
  const window = entry.context_window_tokens ?? 128000;
  const output = entry.max_output_tokens ?? 16384;
  const reserve = entry.compaction_reserve_tokens ?? Math.min(16384, Math.max(1, Math.floor(window / 4)));
  return { window, output, reserve, keep: Math.min(20000, Math.max(1, Math.floor(window / 4))),
    summary: Math.min(2048, output, Math.max(1, Math.floor(reserve * .8))) };
}

export function formValidity(draft: Draft, original: Snapshot): string {
  const p = draft.provider;
  if (p) {
    const saved = draft.mode === 'provider' ? original.providers.find(provider => provider.id === p.id) : undefined;
    if (!p.id.trim()) return '请输入连接 ID。';
    if (!saved && original.providers.some(provider => provider.id === p.id)) return '连接 ID 已存在。';
    if (p.url || p.family === 'ollama') {
      try {
        const url = new URL(p.url);
        if (!(url.protocol === 'https:' || p.family === 'ollama' && url.protocol === 'http:') ||
            /[\s?#\\]/.test(p.url) || url.username || url.password || /(?:^|\/)\.{1,2}(?:\/|$)/.test(p.url) ||
            p.url.includes('@') && p.url.split('/')[2]?.includes('@')) return '请输入有效的服务根地址。';
      } catch { return '请输入有效的服务根地址。'; }
    }
    if (p.family !== 'ollama' && (p.replacing || !saved?.has_key || (saved.base_url ?? '') !== p.url) &&
        (!p.key.trim() || /^[*•]+$/.test(p.key.trim()))) return '请输入此地址的 API Key。';
    if (saved?.family === 'openai' && saved.base_url && !p.url &&
        original.models.some(model => model.entry.provider_id === p.id && model.entry.request?.tool_stream !== undefined)) {
      return '清空地址前，请先从关联模型移除工具流式设置。';
    }
  }
  if (draft.mode === 'provider') return '';
  const { entry } = draft;
  if (!draft.id.trim() || !entry.model.trim()) return '请输入服务端模型名和本机模型 ID。';
  if (!draft.existing && original.models.some(model => model.id === draft.id)) return '本机模型 ID 已存在。';
  const family = p?.family ?? original.providers.find(provider => provider.id === entry.provider_id)?.family;
  if (!family) return '请选择服务连接。';
  if (family === 'openai' && !entry.api) return '请选择接口协议。';
  const positiveInts = [entry.context_window_tokens, entry.max_output_tokens, entry.compaction_reserve_tokens,
    entry.compaction_keep_recent_tokens, entry.compaction_summary_output_tokens];
  if (positiveInts.some(n => n !== undefined && (!Number.isSafeInteger(n) || n <= 0))) return '模型容量和压缩设置须为正整数。';
  const limits = formLimits(entry);
  if ((entry.compaction_summary_output_tokens ?? 0) > Math.min(limits.reserve, limits.output)) return '压缩摘要上限不能超过最大输出或压缩预留。';
  const r = entry.request;
  if (r?.timeout_seconds !== undefined && (!Number.isFinite(r.timeout_seconds) || r.timeout_seconds <= 0)) return '请求超时须为正数。';
  if (r?.sdk_max_retries !== undefined && (!Number.isSafeInteger(r.sdk_max_retries) || r.sdk_max_retries < 0)) return 'SDK 重试次数须为非负整数。';
  if (r?.stream_chunk_timeout_seconds !== undefined && (!Number.isFinite(r.stream_chunk_timeout_seconds) || r.stream_chunk_timeout_seconds < 0)) return '流式分块超时须为非负数。';
  if (entry.profile?.prompt_cache && !entry.profile.prompt_cache.retentions.length) return '请至少选择一个提示缓存时长。';
  return '';
}
