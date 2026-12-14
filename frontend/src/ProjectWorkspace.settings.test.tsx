import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import ProjectWorkspace from './ProjectWorkspace';
import { ApiError, WebApi } from './api';

import { a, fixture, installProjectWorkspaceTestHooks } from './projectWorkspaceTestFixture';

installProjectWorkspaceTestHooks();

it('opens one global cleanup dialog and looks up the same request after a disconnect', async () => {
  const { root } = fixture();
  const policies = vi.fn().mockResolvedValue({ categories: [
    { id: 'tool_outputs', available: true, retention_days: 7 },
    { id: 'cloud_inputs', available: true, retention_days: 3 },
  ] });
  const execute = vi.fn().mockRejectedValue(new TypeError('disconnected'));
  const lookup = vi.fn().mockRejectedValue(new ApiError('cache_cleanup_request_not_found'));
  vi.spyOn(root, 'cacheCleanup').mockReturnValue({ policies, execute, lookup } as unknown as ReturnType<WebApi['cacheCleanup']>);
  sessionStorage.removeItem('naiyue.cache-cleanup.last');
  try {
    render(<ProjectWorkspace api={root} instanceId="fixture-instance" />);
    const settings = screen.getByRole('button', { name: '本机设置' });
    fireEvent.keyDown(settings, { key: 'ArrowDown' });
    fireEvent.click(await screen.findByRole('menuitem', { name: '清理缓存' }));
    const dialog = await screen.findByRole('dialog', { name: '清理缓存' });
    const clean = within(dialog).getByRole('button', { name: '清理所选' }) as HTMLButtonElement;
    expect(clean.disabled).toBe(true);
    fireEvent.click(await within(dialog).findByRole('checkbox', { name: /云输入包缓存/ }));
    expect(clean.disabled).toBe(false);
    fireEvent.click(clean);
    fireEvent.click(clean);
    expect(await within(dialog).findByText('无法确认原操作结果。')).toBeTruthy();
    expect(execute).toHaveBeenCalledTimes(1);
    expect(execute).toHaveBeenCalledWith(expect.any(String), ['cloud_inputs']);
    expect(lookup).toHaveBeenCalledWith(execute.mock.calls[0][0], expect.any(AbortSignal));
    fireEvent.click(within(dialog).getByRole('button', { name: '关闭' }));
    fireEvent.click(await screen.findByRole('button', { name: '进入项目 A' }));
    fireEvent.keyDown(screen.getByRole('button', { name: '本机设置' }), { key: 'ArrowDown' });
    fireEvent.click(await screen.findByRole('menuitem', { name: '清理缓存' }));
    expect(await screen.findByText('无法确认原操作结果。')).toBeTruthy();
    expect(screen.getAllByRole('dialog', { name: '清理缓存' })).toHaveLength(1);
    expect(execute).toHaveBeenCalledTimes(1);
  } finally {
    sessionStorage.removeItem('naiyue.cache-cleanup.last');
  }
});

it('uses a saved cleanup ID only with its original service instance', async () => {
  const { root } = fixture();
  const id = '33333333-3333-3333-3333-333333333333';
  const lookup = vi.fn().mockResolvedValue({ state: 'finished', request_id: id, http_status: 409, error: { code: 'cache_cleanup_busy' } });
  const api = { policies: vi.fn().mockResolvedValue({ categories: [] }), execute: vi.fn(), lookup };
  vi.spyOn(root, 'cacheCleanup').mockReturnValue(api as unknown as ReturnType<WebApi['cacheCleanup']>);
  sessionStorage.setItem('naiyue.cache-cleanup.last', JSON.stringify({ instanceId: 'original', requestId: id, categories: ['tool_outputs'] }));
  try {
    const first = render(<ProjectWorkspace api={root} instanceId="original" />);
    await waitFor(() => expect(lookup).toHaveBeenCalledWith(id, expect.any(AbortSignal)));
    first.unmount();
    lookup.mockClear();
    render(<ProjectWorkspace api={root} instanceId="replacement" />);
    fireEvent.keyDown(screen.getByRole('button', { name: '本机设置' }), { key: 'ArrowDown' });
    fireEvent.click(await screen.findByRole('menuitem', { name: '清理缓存' }));
    expect(await screen.findByText('无法确认原操作结果。')).toBeTruthy();
    expect(lookup).not.toHaveBeenCalled();
    expect(api.execute).not.toHaveBeenCalled();
  } finally {
    sessionStorage.removeItem('naiyue.cache-cleanup.last');
  }
});

it('allows other cleanup categories when a saved category becomes unavailable', async () => {
  const { root } = fixture();
  const id = '33333333-3333-3333-3333-333333333333';
  const policies = vi.fn().mockResolvedValue({ categories: [
    { id: 'tool_outputs', retention_days: 7, available: false },
    { id: 'cloud_inputs', retention_days: 3, available: true },
  ] });
  const lookup = vi.fn().mockResolvedValue({ state: 'finished', request_id: id, http_status: 409, error: { code: 'cache_cleanup_busy' } });
  const execute = vi.fn().mockRejectedValue(new ApiError('cache_cleanup_busy'));
  vi.spyOn(root, 'cacheCleanup').mockReturnValue({ policies, lookup, execute } as unknown as ReturnType<WebApi['cacheCleanup']>);
  sessionStorage.setItem('naiyue.cache-cleanup.last', JSON.stringify({ instanceId: 'original', requestId: id, categories: ['tool_outputs'] }));
  try {
    render(<ProjectWorkspace api={root} instanceId="original" />);
    fireEvent.keyDown(screen.getByRole('button', { name: '本机设置' }), { key: 'ArrowDown' });
    fireEvent.click(await screen.findByRole('menuitem', { name: '清理缓存' }));
    expect((await screen.findByRole('checkbox', { name: /工具输出归档/ }) as HTMLInputElement).checked).toBe(false);
    fireEvent.click(screen.getByRole('checkbox', { name: /云输入包缓存/ }));
    fireEvent.click(screen.getByRole('button', { name: '清理所选' }));
    expect(execute).toHaveBeenCalledWith(expect.any(String), ['cloud_inputs']);
  } finally {
    sessionStorage.removeItem('naiyue.cache-cleanup.last');
  }
});

async function openModelSettings() {
  fireEvent.keyDown(screen.getByRole('button', { name: '本机设置' }), { key: 'ArrowDown' });
  fireEvent.click(await screen.findByRole('menuitem', { name: '模型配置' }));
  return screen.getByRole('dialog', { name: '模型配置' });
}

const emptySnapshot = { state: 'missing', revision: 'fixture-revision', default_model_id: null, models: [], providers: [] };
function mockSnapshot() {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async path => {
    if (path === '/api/v1/models/config') return new Response(JSON.stringify(emptySnapshot));
    return new Response(null, { status: 404 });
  });
}

it('reloads models from settings and preserves the list on failure', async () => {
  const { root } = fixture();
  const fetch = mockSnapshot();
  const refresh = vi.spyOn(root, 'refreshModels').mockImplementationOnce(async () => {
    const updated = { default_model_id: 'B', model_ids: ['A', 'B'] };
    vi.mocked(root.models).mockResolvedValue(updated);
    return updated;
  }).mockRejectedValueOnce(new ApiError('model_config_refresh_failed'));
  try {
    render(<ProjectWorkspace api={root} />);
    const dialog = await openModelSettings();
    const reload = await within(dialog).findByRole('button', { name: '从文件重新加载' });
    fireEvent.click(reload);
    await within(dialog).findByText('模型配置已刷新。');
    fireEvent.click(reload);
    expect((await within(dialog).findByRole('alert')).textContent).toContain('请检查配置文件');
    fireEvent.click(within(dialog).getByRole('button', { name: '关闭' }));
    fireEvent.click(await screen.findByRole('button', { name: /模型与推理强度：B/ }));
    const menu = screen.getByRole('dialog', { name: '模型与推理强度' });
    expect(within(menu).getByRole('radio', { name: 'B' })).toBeTruthy();
    expect(within(menu).queryByText('刷新模型配置')).toBeNull();
    expect(refresh).toHaveBeenCalledTimes(2);
  } finally { fetch.mockRestore(); }
});

it('keeps the latest model list when an earlier model read returns after switching projects', async () => {
  const { root, api } = fixture();
  const project = api(a);
  type Models = Awaited<ReturnType<WebApi['models']>>;
  let finishPrevious!: (value: Models) => void;
  const latest = { default_model_id: 'A', model_ids: ['A', 'Latest'] };
  render(<ProjectWorkspace api={root} />);
  await screen.findByRole('button', { name: /模型与推理强度：A/ });
  vi.mocked(root.models).mockImplementationOnce(() => new Promise(resolve => { finishPrevious = resolve; })).mockResolvedValue(latest);
  fireEvent(window, new Event('naiyue:models-refreshed'));
  fireEvent.click(screen.getByRole('button', { name: '进入项目 A' }));
  await waitFor(() => expect(project.models).toHaveBeenCalled());
  fireEvent.click(screen.getByRole('button', { name: '进入普通对话' }));
  await act(async () => finishPrevious({ default_model_id: 'A', model_ids: ['A', 'Stale'] }));
  fireEvent.click(await screen.findByRole('button', { name: /模型与推理强度：A/ }));
  const menu = screen.getByRole('dialog', { name: '模型与推理强度' });
  expect(await within(menu).findByRole('radio', { name: 'Latest' })).toBeTruthy();
  expect(within(menu).queryByRole('radio', { name: 'Stale' })).toBeNull();
});

it('reconciles an unsaved test by its original ID after disconnect and keeps secrets out of storage', async () => {
  const { root } = fixture();
  const storageKey = 'naiyue.model-settings.pending';
  sessionStorage.removeItem(storageKey);
  let requestId = '', sends = 0, lookups = 0;
  const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(async (path, options) => {
    if (path === '/api/v1/models/config') return new Response(JSON.stringify(emptySnapshot));
    if (path === '/api/v1/models/config/test') {
      sends++;
      const body = JSON.parse(String(options?.body));
      requestId = body.request_id;
      expect(body.change.provider.api_key).toBe('fixture-private');
      expect(options?.headers).toMatchObject({ 'X-Request-ID': requestId, 'X-Service-Instance': root.instanceId });
      expect(JSON.parse(sessionStorage.getItem(storageKey)!)).toEqual({ instanceId: root.instanceId, requestId, action: 'test' });
      throw new TypeError('disconnected');
    }
    if (path === '/api/v1/models/config/requests/test/' + requestId) {
      lookups++;
      return new Response(JSON.stringify({ error: { code: 'model_config_request_not_found' } }), { status: 404 });
    }
    return new Response(null, { status: 404 });
  });
  try {
    render(<ProjectWorkspace api={root} instanceId={root.instanceId} />);
    const dialog = await openModelSettings();
    fireEvent.change(await within(dialog).findByLabelText('服务类型'), { target: { value: 'anthropic' } });
    fireEvent.change(within(dialog).getByLabelText('连接 ID'), { target: { value: 'team' } });
    fireEvent.change(within(dialog).getByLabelText('API Key'), { target: { value: 'fixture-private' } });
    fireEvent.change(within(dialog).getByLabelText('服务端模型名'), { target: { value: 'remote' } });
    const test = within(dialog).getByRole('button', { name: '测试连接' });
    fireEvent.click(test);
    fireEvent.click(test);
    expect((await within(dialog).findByRole('alert')).textContent).toContain('原请求可能已计费');
    expect([sends, lookups]).toEqual([1, 1]);
    expect(sessionStorage.getItem(storageKey)).toBeNull();
    expect((within(dialog).getByLabelText('API Key') as HTMLInputElement).value).toBe('fixture-private');
  } finally {
    sessionStorage.removeItem(storageKey);
    fetch.mockRestore();
  }
});

it('does not query an unconfirmed model settings command against a replacement service', async () => {
  const { root } = fixture();
  const storageKey = 'naiyue.model-settings.pending';
  const api = mockSnapshot();
  sessionStorage.setItem(storageKey, JSON.stringify({
    instanceId: 'previous', requestId: '33333333-3333-4333-8333-333333333333', action: 'save',
  }));
  try {
    render(<ProjectWorkspace api={root} instanceId={root.instanceId} />);
    const dialog = await openModelSettings();
    expect((await within(dialog).findByRole('alert')).textContent).toContain('无法确认保存结果');
    expect(api.mock.calls.some(([url]) => String(url).includes('/requests/'))).toBe(false);
    expect(sessionStorage.getItem(storageKey)).toBeNull();
  } finally { api.mockRestore(); sessionStorage.removeItem(storageKey); }
});

const sharedSnapshot = {
  state: 'ready', revision: 'initial', default_model_id: 'A',
  providers: [{ id: 'team', family: 'anthropic', base_url: null, has_key: true }],
  models: ['A', 'B'].map(id => ({ id, entry: { provider_id: 'team', model: 'remote-' + id } })),
};

it('asks before closing a dirty configuration while its disconnected test is being reconciled', async () => {
  const { root } = fixture();
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
  const lookup = vi.fn().mockImplementation(() => new Promise(() => {}));
  vi.spyOn(root, 'modelSettings').mockReturnValue({
    read: vi.fn().mockResolvedValue(sharedSnapshot), submit: vi.fn().mockRejectedValue(new TypeError('offline')), lookup,
  } as unknown as ReturnType<WebApi['modelSettings']>);
  try {
    render(<ProjectWorkspace api={root} instanceId={root.instanceId} />);
    const dialog = await openModelSettings();
    const model = await within(dialog).findByLabelText('服务端模型名');
    fireEvent.change(model, { target: { value: 'edited-A' } });
    fireEvent.click(within(dialog).getByRole('button', { name: '测试连接' }));
    await within(dialog).findByText('正在核对原请求结果…');
    fireEvent.click(within(dialog).getByRole('button', { name: '关闭' }));
    expect(confirm).toHaveBeenCalledOnce();
    expect((model as HTMLInputElement).value).toBe('edited-A');
    expect(screen.getByRole('dialog', { name: '模型配置' })).toBe(dialog);
  } finally { sessionStorage.removeItem('naiyue.model-settings.pending'); }
});

it('shows a recovered test as the result for its original configuration after a reload', async () => {
  const { root } = fixture();
  const requestId = '33333333-3333-4333-8333-333333333333';
  const submit = vi.fn();
  const lookup = vi.fn().mockResolvedValue({
    request_id: requestId, state: 'finished',
    result: { request_id: requestId, outcome: 'passed', reason: 'text_received', elapsed_ms: 70 },
  });
  vi.spyOn(root, 'modelSettings').mockReturnValue({
    read: vi.fn().mockResolvedValue(sharedSnapshot), submit, lookup,
  } as unknown as ReturnType<WebApi['modelSettings']>);
  sessionStorage.setItem('naiyue.model-settings.pending', JSON.stringify({ instanceId: root.instanceId, requestId, action: 'test' }));
  try {
    render(<ProjectWorkspace api={root} instanceId={root.instanceId} />);
    const dialog = await openModelSettings();
    const model = await within(dialog).findByLabelText('服务端模型名');
    expect((model as HTMLInputElement).value).toBe('remote-A');
    await within(dialog).findByText(/该结果仅对应当时提交的配置/);
    expect(within(dialog).queryByText('测试成功')).toBeNull();
    expect(lookup).toHaveBeenCalledExactlyOnceWith('test', requestId, expect.any(AbortSignal));
    expect(submit).not.toHaveBeenCalled();
  } finally { sessionStorage.removeItem('naiyue.model-settings.pending'); }
});

it('lists all models affected by changing only a shared API key', async () => {
  const { root } = fixture();
  vi.spyOn(root, 'modelSettings').mockReturnValue({
    read: vi.fn().mockResolvedValue(sharedSnapshot),
  } as unknown as ReturnType<WebApi['modelSettings']>);
  render(<ProjectWorkspace api={root} />);
  const dialog = await openModelSettings();
  fireEvent.click(await within(dialog).findByRole('button', { name: '编辑连接 team' }));
  fireEvent.click(within(dialog).getByRole('button', { name: '更换密钥' }));
  fireEvent.change(within(dialog).getByLabelText('API Key'), { target: { value: 'fixture-replacement' } });
  expect(within(dialog).getByText('受影响的模型：A、B')).toBeTruthy();
});
