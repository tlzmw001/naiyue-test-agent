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

it('refreshes model configuration from the model menu and preserves the list on failure', async () => {
  const { root } = fixture();
  const refresh = vi.spyOn(root, 'refreshModels').mockImplementationOnce(async () => {
    const updated = { default_model_id: 'B', model_ids: ['A', 'B'] };
    vi.mocked(root.models).mockResolvedValue(updated);
    return updated;
  }).mockRejectedValueOnce(new ApiError('model_config_refresh_failed'));
  render(<ProjectWorkspace api={root} />);
  fireEvent.click(await screen.findByRole('button', { name: /模型与推理强度：A/ }));
  const menu = screen.getByRole('dialog', { name: '模型与推理强度' });
  fireEvent.click(within(menu).getByRole('button', { name: '刷新模型配置' }));
  expect(await within(menu).findByRole('radio', { name: 'B' })).toBeTruthy();
  expect(within(menu).getByText('模型配置已刷新。')).toBeTruthy();
  fireEvent.click(within(menu).getByRole('button', { name: '刷新模型配置' }));
  expect((await within(menu).findByRole('alert')).textContent).toContain('请检查配置文件');
  expect(within(menu).getByRole('radio', { name: 'B' })).toBeTruthy();
  expect(refresh).toHaveBeenCalledTimes(2);
});

it('keeps the latest model list when an earlier refresh returns after switching projects', async () => {
  const { root, api } = fixture();
  const project = api(a);
  type Models = Awaited<ReturnType<WebApi['models']>>;
  let finishPrevious!: (value: Models) => void;
  const previous = new Promise<Models>(resolve => { finishPrevious = resolve; });
  vi.spyOn(root, 'refreshModels').mockReturnValue(previous);
  vi.spyOn(project, 'refreshModels').mockImplementationOnce(async () => {
    const latest = { default_model_id: 'A', model_ids: ['A', 'Latest'] };
    vi.mocked(root.models).mockResolvedValue(latest);
    vi.mocked(project.models).mockResolvedValue(latest);
    return latest;
  });
  render(<ProjectWorkspace api={root} />);
  async function refreshFromMenu() {
    fireEvent.click(await screen.findByRole('button', { name: /模型与推理强度：A/ }));
    const menu = screen.getByRole('dialog', { name: '模型与推理强度' });
    fireEvent.click(within(menu).getByRole('button', { name: '刷新模型配置' }));
    fireEvent.keyDown(menu, { key: 'Escape' });
  }
  await refreshFromMenu();
  fireEvent.click(screen.getByRole('button', { name: '进入项目 A' }));
  await refreshFromMenu();
  await waitFor(() => expect(project.models).toHaveBeenCalledTimes(2));
  fireEvent.click(screen.getByRole('button', { name: '进入普通对话' }));
  await act(async () => finishPrevious({ default_model_id: 'A', model_ids: ['A', 'Stale'] }));
  fireEvent.click(await screen.findByRole('button', { name: /模型与推理强度：A/ }));
  const menu = screen.getByRole('dialog', { name: '模型与推理强度' });
  expect(await within(menu).findByRole('radio', { name: 'Latest' })).toBeTruthy();
  expect(within(menu).queryByRole('radio', { name: 'Stale' })).toBeNull();
});
