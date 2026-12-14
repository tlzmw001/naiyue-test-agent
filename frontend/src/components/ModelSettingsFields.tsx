import type { ReactNode } from 'react';
import type { Entry, Family, Provider, Snapshot } from '../modelSettingsApi';
import { cacheRetentions, effectiveLevel, families, formLimits, levelLabels, protocolLabel, thinkingLevels,
  type ModelDraft, type ProviderDraft } from '../modelSettingsDraft';
import styles from './ModelSettingsDialog.module.css';

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return <label className={styles.field}><span>{label}</span>{children}</label>;
}
function OptionalNumber({ label, value, placeholder, min = 1, step = 1, name, set }: {
  label: string; value?: number; placeholder?: number; min?: number; step?: number | 'any'; name?: string; set: (value?: number) => void;
}) {
  return <Field label={label}><input name={name} type="number" min={min} step={step} placeholder={placeholder?.toString()}
    value={value ?? ''} onChange={event => set(event.currentTarget.value === '' ? undefined : event.currentTarget.valueAsNumber)} /></Field>;
}
function patch<K extends keyof Entry>(entry: Entry, group: K, key: keyof NonNullable<Entry[K]>, value: unknown): Entry {
  const values: Record<PropertyKey, unknown> = { ...entry[group] as object, [key]: value };
  if (value === undefined) delete values[key];
  if (Object.keys(values).length || entry[group] && Object.keys(entry[group] as object).length === 0) return { ...entry, [group]: values };
  const next = { ...entry }; delete next[group]; return next;
}
function tri(value?: boolean) { return value === undefined ? '' : String(value); }
function readTri(value: string) { return value === '' ? undefined : value === 'true'; }

export function ConnectionFields({ draft, saved, affected, change }: {
  draft: ProviderDraft; saved?: Provider; affected?: string[]; change: (value: ProviderDraft) => void;
}) {
  const changed = !!saved && (saved.base_url ?? '') !== draft.url;
  const required = !saved?.has_key || changed;
  return <div className={styles.fields}>
    <Field label="连接 ID"><input name="provider-id" value={draft.id} readOnly={!!saved} onChange={e => change({ ...draft, id: e.target.value })} /></Field>
    <Field label="服务类型"><select value={draft.family} disabled={!!saved} onChange={e => change({ ...draft,
      family: e.target.value as Family, url: '', key: '', replacing: true })}>
      {Object.entries(families).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
    </select></Field>
    <Field label="服务根地址"><input name="provider-url" value={draft.url} spellCheck={false}
      placeholder={draft.family === 'ollama' ? 'http://127.0.0.1:11434' : '留空使用 SDK 默认地址'}
      onChange={e => change({ ...draft, url: e.target.value, key: '' })} /></Field>
    {draft.family !== 'ollama' && <div className={styles.field}>
      {required || draft.replacing ? <>
        <Field label="API Key"><input name="provider-key" type="password" autoComplete="new-password" value={draft.key}
          onChange={e => change({ ...draft, key: e.target.value })} /></Field>
        {changed && <small>地址已更改，需要重新输入 API Key。</small>}
        {!required && <button type="button" onClick={() => change({ ...draft, key: '', replacing: false })}>使用原密钥</button>}
      </> : <><span>API Key 已配置，保存时使用原密钥。</span>
        <button type="button" onClick={() => change({ ...draft, key: '', replacing: true })}>更换密钥</button></>}
    </div>}
    {(changed || !!draft.key.trim()) && affected && <p className={styles.full}>受影响的模型：{affected.length ? affected.join('、') : '无关联模型'}</p>}
  </div>;
}

export function BasicFields({ draft, snapshot, change, selectConnection, setProtocol, setProvider, openProvider }: {
  draft: ModelDraft; snapshot: Snapshot; change: (value: ModelDraft) => void;
  selectConnection: (provider?: Provider) => void; setProtocol: (api: Entry['api']) => void; setProvider: (provider: ProviderDraft) => void; openProvider: (provider: Provider) => void;
}) {
  const entry = draft.entry;
  const provider = draft.provider ?? snapshot.providers.find(p => p.id === entry.provider_id);
  return <>
    <div className={styles.fields}>
      <Field label="服务连接"><select value={draft.provider ? 'new' : 'saved:' + entry.provider_id} onChange={e => {
        const value = e.target.value;
        selectConnection(snapshot.providers.find(p => 'saved:' + p.id === value));
      }}>
        {snapshot.providers.map(p => <option key={p.id} value={'saved:' + p.id}>{p.id} · {families[p.family]}</option>)}
        <option value="new">新建连接</option>
      </select></Field>
      {provider?.family === 'openai' ? <Field label="接口协议"><select name="model-api" value={entry.api ?? ''}
        onChange={e => setProtocol((e.target.value || undefined) as Entry['api'])}>
        <option value="">请选择</option><option value="chat_completions">Chat Completions</option><option value="responses">Responses</option>
      </select></Field> : provider && <div className={styles.field}>接口协议<span>{protocolLabel(provider.family)}</span></div>}
    </div>
    {draft.provider ? <fieldset><legend>新连接</legend><ConnectionFields draft={draft.provider} change={setProvider} /></fieldset> : provider && 'has_key' in provider &&
      <div className={styles.connectionSummary}><span>{provider.base_url ?? 'SDK 默认地址'} · {provider.has_key ? '密钥已配置' : families[provider.family]} · {snapshot.models.filter(m => m.entry.provider_id === provider.id).length} 个模型</span>
        <button type="button" onClick={() => openProvider(provider)}>编辑连接</button></div>}
    <div className={styles.fields}>
      <Field label="服务端模型名"><input value={entry.model} onChange={e => change({ ...draft, id: draft.idEdited ? draft.id : e.target.value,
        entry: { ...entry, model: e.target.value } })} /></Field>
      <Field label="本机模型 ID"><input name="model-id" readOnly={draft.existing} value={draft.id} onChange={e => change({ ...draft, id: e.target.value, idEdited: true })} /></Field>
      <OptionalNumber label="上下文窗口（tokens）" value={entry.context_window_tokens} placeholder={128000}
        set={value => change({ ...draft, entry: { ...entry, context_window_tokens: value } })} />
      <OptionalNumber label="最大输出（tokens）" value={entry.max_output_tokens} placeholder={16384}
        set={value => change({ ...draft, entry: { ...entry, max_output_tokens: value } })} />
      <Field label="图片输入"><select value={tri(entry.profile?.image_inputs)} onChange={e => change({ ...draft, entry: patch(entry, 'profile', 'image_inputs', readTri(e.target.value)) })}>
        <option value="">跟随适配器</option><option value="true">支持</option><option value="false">不支持</option>
      </select></Field>
    </div>
  </>;
}

export function ThinkingFields({ entry, family, change }: { entry: Entry; family?: Family; change: (entry: Entry) => void }) {
  const thinking = entry.thinking;
  const available = thinkingLevels(family);
  const selected = thinking?.supported_levels ?? [];
  const fallback = thinking && effectiveLevel(thinking);
  function toggle(level: string) {
    const levels = selected.includes(level) ? selected.filter(value => value !== level) : [...selected, level];
    const current = thinking?.default_level ?? 'model_default';
    if (selected.includes(level) && current === level && !window.confirm('移除当前默认档位后，将由模型决定。继续吗？')) return;
    const next = { ...entry };
    if (levels.length) next.thinking = { supported_levels: levels, default_level: current === level && !levels.includes(level) ? 'model_default' : current };
    else delete next.thinking;
    change(next);
  }
  return <>
    <fieldset><legend>可切换的推理档位</legend><div className={styles.checks}>
      {available.map(level => <label key={level}><input type="checkbox" checked={selected.includes(level)}
        onChange={() => toggle(level)} />{levelLabels[level]}（{level}）</label>)}
    </div></fieldset>
    <Field label="默认推理档位"><select name="default-thinking" disabled={!selected.length} value={thinking?.default_level ?? 'model_default'}
      onChange={e => change({ ...entry, thinking: { supported_levels: selected, default_level: e.target.value } })}>
      <option value="model_default">由模型决定</option>
      {thinking && !selected.includes(thinking.default_level) && thinking.default_level !== 'model_default' &&
        <option value={thinking.default_level}>{thinking.default_level}（当前回落到 {fallback}）</option>}
      {selected.map(level => <option key={level} value={level}>{levelLabels[level]}（{level}）</option>)}
    </select></Field>
  </>;
}

export function AdvancedFields({ entry, family, custom, change }: {
  entry: Entry; family?: Family; custom: boolean; change: (entry: Entry) => void;
}) {
  const limits = formLimits(entry);
  const cache = entry.profile?.prompt_cache;
  const protocols = family === 'anthropic' ? ['anthropic'] : family === 'openai' ? ['openai', 'openai_options'] : [];
  const request = entry.request;
  function updateCache(next: NonNullable<Entry['profile']>['prompt_cache']) {
    let updated = patch(entry, 'profile', 'prompt_cache', next);
    if (request?.prompt_cache?.retention && (!next || !next.retentions.includes(request.prompt_cache.retention))) {
      updated = patch(updated, 'request', 'prompt_cache', undefined);
    }
    change(updated);
  }
  return <>
    <fieldset><legend>模型请求</legend><div className={styles.fields}>
      <OptionalNumber label="请求超时（秒）" value={request?.timeout_seconds} placeholder={60} min={0} step="any"
        set={value => change(patch(entry, 'request', 'timeout_seconds', value))} />
      {family !== 'ollama' && <OptionalNumber label="SDK 重试次数" value={request?.sdk_max_retries} placeholder={2} min={0}
        set={value => change(patch(entry, 'request', 'sdk_max_retries', value))} />}
      {family === 'openai' && <OptionalNumber label="流式分块超时（秒，0 关闭）" value={request?.stream_chunk_timeout_seconds} min={0} step="any"
        set={value => change(patch(entry, 'request', 'stream_chunk_timeout_seconds', value))} />}
      {custom && entry.api === 'chat_completions' && <Field label="工具流式"><select value={tri(request?.tool_stream)} onChange={e => change(patch(entry, 'request', 'tool_stream', readTri(e.target.value)))}>
        <option value="">未指定</option><option value="true">开启</option><option value="false">关闭</option>
      </select></Field>}
      {entry.api === 'chat_completions' && <Field label="推理输出"><select value={entry.profile?.reasoning_output ?? ''}
        onChange={e => change(patch(entry, 'profile', 'reasoning_output', e.target.value || undefined))}>
        <option value="">未指定</option><option value="reasoning_content">reasoning_content</option>
      </select></Field>}
      {entry.api === 'responses' && <Field label="推理摘要"><select value={request?.reasoning_summary ?? ''}
        onChange={e => change(patch(entry, 'request', 'reasoning_summary', e.target.value || undefined))}>
        <option value="">未指定</option>{['auto', 'concise', 'detailed'].map(value => <option key={value}>{value}</option>)}
      </select></Field>}
    </div></fieldset>
    <fieldset><legend>上下文压缩</legend><div className={styles.fields}>
      <OptionalNumber label="压缩预留（tokens）" value={entry.compaction_reserve_tokens} placeholder={limits.reserve}
        set={value => change({ ...entry, compaction_reserve_tokens: value })} />
      <OptionalNumber label="保留近期内容（tokens）" value={entry.compaction_keep_recent_tokens} placeholder={limits.keep}
        set={value => change({ ...entry, compaction_keep_recent_tokens: value })} />
      <OptionalNumber name="summary-limit" label="压缩摘要上限（tokens）" value={entry.compaction_summary_output_tokens} placeholder={limits.summary}
        set={value => change({ ...entry, compaction_summary_output_tokens: value })} />
    </div></fieldset>
    {!!protocols.length && <fieldset><legend>提示缓存</legend><div className={styles.fields}>
      <Field label="缓存协议"><select value={cache === false ? 'disabled' : cache?.protocol ?? ''} onChange={e => {
        const value = e.target.value;
        updateCache(value === '' ? undefined : value === 'disabled' ? false : { protocol: value, retentions: [] });
      }}><option value="">未声明</option><option value="disabled">关闭</option>
        {protocols.map(protocol => <option key={protocol}>{protocol}</option>)}</select></Field>
      {cache && <>
        <Field label="请求缓存时长"><select value={request?.prompt_cache?.retention ?? ''} onChange={e => change(patch(entry, 'request', 'prompt_cache',
          e.target.value ? { retention: e.target.value } : undefined))}>
          <option value="">跟随默认</option>{cache.retentions.map(value => <option key={value}>{value}</option>)}
        </select></Field>
        <div className={styles.full}><span>可用时长</span><div className={styles.checks}>
          {cacheRetentions[cache.protocol]?.map(value => <label key={value}><input type="checkbox" checked={cache.retentions.includes(value)}
            onChange={e => updateCache({ ...cache, retentions: e.target.checked ? [...cache.retentions, value] : cache.retentions.filter(v => v !== value) })} />{value}</label>)}
        </div></div>
      </>}
    </div></fieldset>}
    <fieldset><legend>Wiki 页面维护</legend>
      <Field label="模型输出格式"><select value={entry.profile?.memory_output ?? ''} onChange={e => change(patch(entry, 'profile', 'memory_output', e.target.value || undefined))}>
        <option value="">跟随默认（text）</option>{['text', 'json_schema', 'function_calling'].map(value => <option key={value}>{value}</option>)}
      </select></Field>
    </fieldset>
  </>;
}
