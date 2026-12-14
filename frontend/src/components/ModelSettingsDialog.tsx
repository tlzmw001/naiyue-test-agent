import { useEffect, useRef, useState } from 'react';
import type { Change, Entry, Provider, ProviderEdit } from '../modelSettingsApi';
import { compatibleEntry, editModel, editProvider, families, formValidity, newModel, newProvider, protocolLabel,
  type Draft, type ModelDraft, type ProviderDraft } from '../modelSettingsDraft';
import type { useModelSettings } from '../useModelSettings';
import { AdvancedFields, BasicFields, ConnectionFields, Field, ThinkingFields } from './ModelSettingsFields';
import styles from './ModelSettingsDialog.module.css';

const tabs = ['基础配置', '推理档位', '高级设置'] as const;
type Tab = typeof tabs[number];
const focusForReason: Record<string, [Tab, string]> = {
  provider_url_invalid: ['基础配置', 'provider-url'], provider_key_required: ['基础配置', 'provider-key'],
  provider_id_conflict: ['基础配置', 'provider-id'], model_id_conflict: ['基础配置', 'model-id'],
  model_api_invalid: ['基础配置', 'model-api'], thinking_levels_invalid: ['推理档位', 'default-thinking'],
  compaction_limit_invalid: ['高级设置', 'summary-limit'],
};
const outcomeLabels = { passed: '测试成功', inconclusive: '测试未确认', failed: '测试失败' };
const hints: Record<string, string> = {
  text_received: '已收到完整文本。',
  unexpected_tool: '模型返回了工具调用，请核对模型和协议。',
  length: '短请求额度已用完。请检查默认推理档位和输出上限。',
  no_text: '响应没有可见文本，请核对请求设置。',
  unknown_stop: '未收到可确认的结束状态，请核对接口协议。',
  response_error: '已收到响应，请检查模型是否能正常生成文本。',
  bad_request: '检查服务根地址、接口协议、模型名和请求参数。',
  not_found: '检查服务根地址、接口协议和模型名。',
  authentication_failed: '检查 API Key 是否有效。',
  permission_denied: '检查模型权限和 API Key。',
  limit_unspecified: '检查额度或限流状态。',
  timeout: '检查地址、代理和响应时间。',
  connection_error: '检查服务地址和网络设置。',
  redirect_rejected: '请填写最后一个受信任的服务根地址。',
  server_error: '检查供应商服务状态后再试。',
};
const same = (left: unknown, right: unknown) => JSON.stringify(left) === JSON.stringify(right);

export default function ModelSettingsDialog({ settings, preferred, close }: {
  settings: ReturnType<typeof useModelSettings>; preferred?: string; close: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const detailTitle = useRef<HTMLHeadingElement>(null);
  const [draft, setDraft] = useState<Draft>();
  const [tab, setTab] = useState<Tab>('基础配置');
  const [mobileDetail, setMobileDetail] = useState(false);
  const { snapshot, feedback, pending, busy } = settings;
  const previousModel = useRef(preferred);
  const editor = useRef(Symbol('model settings editor'));
  const providerDraft = draft?.provider;
  const originalProvider = draft?.mode === 'provider' ? snapshot?.providers.find(p => p.id === draft.provider.id) : undefined;
  const originalModel = draft?.mode === 'model' && draft.existing ? snapshot?.models.find(m => m.id === draft.id) : undefined;
  const activeProvider = providerDraft ?? (draft?.mode === 'model' ? snapshot?.providers.find(p => p.id === draft.entry.provider_id) : undefined);
  const family = activeProvider?.family;
  const custom = !!(providerDraft?.url ?? (activeProvider && 'base_url' in activeProvider && activeProvider.base_url));
  const linked = originalProvider ? snapshot?.models.filter(model => model.entry.provider_id === originalProvider.id) ?? [] : [];
  const issue = draft && snapshot ? formValidity(draft, snapshot) : '';
  const conflict = feedback.code === 'model_config_conflict' || feedback.code === 'service_instance_mismatch';
  const original = draft?.mode === 'provider' ? originalProvider && editProvider(originalProvider)
    : draft?.mode === 'model' && (originalModel ? editModel(originalModel) : newModel());
  const dirty = !!draft && (draft.mode === 'provider' ? !!original && !same(draft.provider, original)
    : !same({ ...draft, idEdited: false }, { ...(original as ModelDraft), idEdited: false }));

  useEffect(() => {
    const node = dialog.current;
    node?.showModal(); closeButton.current?.focus();
    return () => { if (node?.open) node.close(); };
  }, []);

  useEffect(() => {
    if (!snapshot) { setDraft(undefined); return; }
    const model = snapshot.models.find(row => row.id === previousModel.current) ??
      snapshot.models.find(row => row.id === snapshot.default_model_id) ?? snapshot.models[0];
    setDraft(model ? editModel(model) : newModel());
    if (!model) setMobileDetail(true);
  }, [snapshot]);
  useEffect(() => {
    if (conflict) setDraft(current => current?.provider ? { ...current, provider: { ...current.provider, key: '', replacing: false } } : current);
  }, [conflict]);

  const fieldError = focusForReason[feedback.reason ?? ''];
  useEffect(() => {
    if (!fieldError || conflict) return;
    setTab(fieldError[0]);
    const frame = requestAnimationFrame(() => {
      const input = dialog.current?.querySelector<HTMLElement>('[name="' + fieldError[1] + '"]');
      input?.setAttribute('aria-invalid', 'true');
      input?.setAttribute('aria-describedby', 'model-settings-error');
      input?.focus();
    });
    const node = dialog.current;
    return () => {
      cancelAnimationFrame(frame);
      const input = node?.querySelector<HTMLElement>('[name="' + fieldError[1] + '"]');
      input?.removeAttribute('aria-invalid');
      input?.removeAttribute('aria-describedby');
    };
  }, [conflict, fieldError]);

  function canDiscard() {
    if (!dirty) return true;
    const pendingNote = pending?.action === 'test' ? '已发出的测试可能仍会执行。'
      : pending?.action === 'save' ? '已发出的保存可能仍会生效。' : '';
    return window.confirm('放弃当前未保存的更改？' + pendingNote);
  }
  function leave(next: () => void) {
    if (!busy && canDiscard()) next();
  }
  function show(next: Draft) {
    settings.clearFeedback(); setDraft(next); setTab('基础配置'); setMobileDetail(true);
    if (next.mode === 'model') previousModel.current = next.id;
    requestAnimationFrame(() => detailTitle.current?.focus());
  }
  function openProvider(provider: Provider, target?: string) {
    leave(() => {
      const linked = snapshot?.models.filter(model => model.entry.provider_id === provider.id) ?? [];
      show({ mode: 'provider', provider: editProvider(provider), target: target ?? (linked.length === 1 ? linked[0].id : '') });
    });
  }
  function edit(next: Draft) {
    settings.clearFeedback(); setDraft(next);
  }
  function reset() {
    if (!snapshot) return;
    const model = snapshot.models.find(m => m.id === previousModel.current) ??
      snapshot.models.find(m => m.id === snapshot.default_model_id);
    show(model ? editModel(model) : newModel());
  }
  function reconcile(next: ModelDraft, target: Provider | ProviderDraft, api?: Entry['api']) {
    const hasAddress = 'url' in target ? !!target.url : !!target.base_url;
    const mapped = compatibleEntry(next.entry, target.family, hasAddress, api);
    if (mapped.removed.length && !window.confirm('此操作会移除以下不兼容的设置：\n' + mapped.removed.join('、') + '\n继续吗？')) return;
    edit({ ...next, entry: { ...mapped.entry, provider_id: target.id } });
  }
  function makeChange(): Change {
    if (!draft) return {};
    const p = draft.provider;
    const provider: ProviderEdit | undefined = p ? { id: p.id, family: p.family, op: draft.mode === 'provider' ? 'update' : 'create',
      base_url: p.url || null, ...(p.family !== 'ollama' && p.key ? { api_key: p.key } : {}) } : undefined;
    if (draft.mode === 'provider') return dirty && provider ? { provider } : {};
    if (draft.existing && !dirty) return {};
    return { model: { id: draft.id, op: draft.existing ? 'update' : 'create', entry: draft.entry },
      ...(provider ? { provider } : {}), ...(draft.makeDefault ? { make_default: true } : {}) };
  }
  function submit(action: 'test' | 'save') {
    if (!snapshot || !draft || issue || busy || conflict) return;
    const target = draft.mode === 'model' ? draft.id : draft.target;
    const change = makeChange();
    if (action === 'test' && !target || action === 'save' && !dirty) return;
    if (action === 'save' && draft.mode === 'model') previousModel.current = draft.id;
    const modelName = draft.mode === 'model' ? draft.entry.model : linked.find(model => model.id === target)?.entry.model;
    const testLabel = modelName && modelName !== target ? target + ' · ' + modelName : target;
    void settings.submit(action, { revision: snapshot.revision, change,
      ...(action === 'test' ? { test_model_id: target } : {}) }, action === 'test' ? { target: testLabel, editor: editor.current } : undefined);
  }
  const result = feedback.test;
  const currentTest = feedback.editor === editor.current;
  const requestClose = () => {
    if (canDiscard()) {
      if (feedback.test) settings.clearFeedback();
      close();
    }
  };
  return <dialog ref={dialog} className={styles.dialog} aria-labelledby="model-settings-title"
    onCancel={event => { event.preventDefault(); requestClose(); }}>
    <header className={styles.header}>
      <div><h2 id="model-settings-title">模型配置</h2><p>适用于本机所有项目。保存会应用磁盘上的完整配置。</p></div>
      <button type="button" ref={closeButton} onClick={requestClose}>关闭</button>
    </header>
    <div className={styles.body} data-detail={mobileDetail && !!snapshot}>
      <aside className={styles.navigation} aria-label="已配置模型">
        <button type="button" className={styles.add} disabled={!snapshot || busy} onClick={() => leave(() => show(newModel()))}>＋ 新增模型</button>
        <div className={styles.groups}>
          {snapshot?.providers.map(provider => <section key={provider.id}>
            <div className={styles.provider}><span title={provider.id}><strong>{provider.id}</strong><small>{families[provider.family]}</small></span>
              <button type="button" disabled={busy} aria-label={'编辑连接 ' + provider.id} onClick={() => openProvider(provider)}>编辑</button></div>
            {snapshot.models.filter(model => model.entry.provider_id === provider.id).map(model =>
              <button className={styles.modelRow} type="button" key={model.id} aria-current={draft?.mode === 'model' && draft.id === model.id && draft.existing ? 'true' : undefined}
                disabled={busy} onClick={() => {
                  if (originalModel?.id === model.id) { setMobileDetail(true); return; }
                  leave(() => show(editModel(model)));
                }}><span>{model.id}</span>{snapshot.default_model_id === model.id && <small>默认</small>}</button>)}
          </section>)}
        </div>
        <button type="button" disabled={busy} onClick={() => leave(() => void settings.reload())}>从文件重新加载</button>
      </aside>
      <main className={styles.detail}>
        {settings.readError ? <p role="alert">{settings.readError} <button type="button" disabled={busy} onClick={() => void settings.read()}>重新读取配置</button></p>
          : !snapshot || !draft ? <p role="status">正在读取模型配置…</p> : <>
            <button className={styles.back} type="button" disabled={busy} onClick={() => leave(() => {
              reset(); setMobileDetail(false); requestAnimationFrame(() => dialog.current?.querySelector<HTMLButtonElement>('aside button')?.focus());
            })}>返回列表</button>
            <div className={styles.detailHeader}>
              <div><h3 ref={detailTitle} tabIndex={-1}>{draft.mode === 'provider' ? draft.provider.id : draft.existing ? draft.id : '新增模型'}</h3>
                {draft.mode === 'provider' ? <small>共享连接 · {linked.length} 个模型</small>
                  : originalModel?.entry.model && originalModel.entry.model !== draft.id && <small>{originalModel.entry.model}</small>}</div>
              {draft.mode === 'model' && <label className={styles.defaultChoice}><input type="checkbox" checked={!snapshot.models.length || snapshot.default_model_id === draft.id || draft.makeDefault}
                disabled={busy || !snapshot.models.length || snapshot.default_model_id === draft.id}
                onChange={e => edit({ ...draft, makeDefault: e.target.checked })} />新会话默认</label>}
            </div>
            {draft.mode === 'model' && <div className={styles.tabs} role="group" aria-label="配置分组">
              {tabs.map(value => <button aria-pressed={tab === value} type="button" key={value} onClick={() => setTab(value)}>{value}</button>)}
            </div>}
            <fieldset className={styles.editor} disabled={busy || conflict}>
              {draft.mode === 'provider' ? <>
                <ConnectionFields draft={draft.provider} saved={originalProvider} affected={linked.map(m => m.id)} change={p => edit({ ...draft, provider: p })} />
                {linked.length > 0 && <Field label="测试目标"><select value={draft.target} onChange={e => edit({ ...draft, target: e.target.value })}>
                  <option value="">选择关联模型</option>
                  {linked.map(model => <option key={model.id} value={model.id}>{model.id} · {model.entry.model} · {protocolLabel(family, model.entry.api)}</option>)}
                </select></Field>}
              </> : tab === '基础配置' ? <BasicFields draft={draft} snapshot={snapshot} change={edit}
                openProvider={provider => openProvider(provider, originalModel?.entry.provider_id === provider.id ? originalModel.id : undefined)}
                selectConnection={selected => {
                  if (selected) reconcile({ ...draft, provider: undefined }, selected, draft.entry.api);
                  else { const p = newProvider(); reconcile({ ...draft, provider: p }, p, draft.entry.api); }
                }}
                setProtocol={api => { if (activeProvider) reconcile(draft, activeProvider, api); }}
                setProvider={p => {
                  if (draft.provider?.family === p.family && !!draft.provider.url === !!p.url) {
                    edit({ ...draft, provider: p, entry: { ...draft.entry, provider_id: p.id } });
                  } else reconcile({ ...draft, provider: p }, p, draft.entry.api);
                }} /> : tab === '推理档位'
                ? <ThinkingFields entry={draft.entry} family={family} change={entry => edit({ ...draft, entry })} />
                : <AdvancedFields entry={draft.entry} family={family} custom={custom} change={entry => edit({ ...draft, entry })} />}
            </fieldset>
          </>}
      </main>
    </div>
    <footer className={styles.footer}>
      <div role="status" className={styles.feedback}>
        {pending && <p>{pending.phase === 'checking' ? '正在核对原请求结果…' : pending.action === 'test' ? '正在测试连接…' : '正在保存并应用…'}</p>}
        {settings.reloading && <p>正在重新加载…</p>}
        {feedback.message && <p>{feedback.message}</p>}
        {feedback.error && <p id="model-settings-error" role="alert">{feedback.error} {conflict && feedback.code === 'model_config_conflict' &&
          <button type="button" onClick={() => leave(() => { settings.clearFeedback(); void settings.read(); })}>重新读取配置</button>}</p>}
        {settings.runtimeFailed && <p role="alert">配置已应用，模型列表读取失败。 <button type="button" onClick={settings.rereadRuntime}>重新读取模型列表</button></p>}
        {result && <p data-outcome={result.outcome}><strong>{currentTest ? outcomeLabels[result.outcome] : '原请求核对结果 · ' + outcomeLabels[result.outcome]}</strong>
          {feedback.target && ' · ' + feedback.target} · {result.elapsed_ms} 毫秒。
          {!currentTest && <span>该结果仅对应当时提交的配置，当前配置尚未验证。</span>}
          {hints[result.reason] ?? '请检查配置、网络或供应商状态。'}</p>}
        {issue && dirty && !busy && !feedback.error && <p>{issue}</p>}
      </div>
      {draft && snapshot && <div className={styles.actions} data-detail={mobileDetail}>
        {(draft.mode === 'model' || linked.length > 0) && <div className={styles.test}><button type="button" disabled={busy || conflict || !!issue || draft.mode === 'provider' && !draft.target}
          onClick={() => submit('test')}>测试连接</button><small>发送一次短文本请求，可能产生费用，不会保存。</small></div>}
        <div className={styles.apply}><button type="button" disabled={busy} onClick={() => leave(reset)}>取消</button>
          <button type="button" className={styles.primary} disabled={busy || conflict || !!issue || !dirty} onClick={() => submit('save')}>保存并应用</button></div>
      </div>}
    </footer>
  </dialog>;
}
