import { cleanup } from '@testing-library/react';
import { afterAll, afterEach, beforeAll, vi } from 'vitest';
import { WebApi } from './api';
import type { SessionView } from './types';

// jsdom models open state only; native dialog focus is checked in the browser.
export function installProjectWorkspaceTestHooks() {
  beforeAll(() => {
    Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value() { this.setAttribute('open', ''); } });
    Object.defineProperty(HTMLDialogElement.prototype, 'close', { configurable: true, value() { this.removeAttribute('open'); } });
  });
  afterEach(cleanup);
  afterAll(() => { delete (HTMLDialogElement.prototype as Partial<HTMLDialogElement>).showModal; delete (HTMLDialogElement.prototype as Partial<HTMLDialogElement>).close; });
}

export const a = '11111111-1111-1111-1111-111111111111', b = '22222222-2222-2222-2222-222222222222';
export function fixture() {
  const apis = new Map<string, WebApi>();
  function api(scope: string): WebApi {
    if (apis.has(scope)) return apis.get(scope)!;
    const value = new WebApi('test-token', scope, 'f'.repeat(32)); apis.set(scope, value);
    const view: SessionView = { session_id: 'same', title: `会话 ${scope === a ? 'A' : 'B'}`, model_id: 'A', workspace_root: `/projects/${scope}`, state: 'ready',
      updated_at: '2026-10-24T10:00:00Z', last_run_status: null, messages: [], busy: false, can_run: true, has_compaction: false,
      active_run_id: null, latest_run_id: null, active_tools: [], permission_mode: 'Default', manual_review_required: false, pending_approval: false, live: null };
    vi.spyOn(value, 'forScope').mockImplementation(api);
    vi.spyOn(value, 'projects').mockResolvedValue({ items: [a, b].map((id, index) => ({ project_id: id, name: `项目 ${index ? 'B' : 'A'}`,
      source: { path: `/projects/${id}` }, trusted: true, revision: 1, lifecycle: 'active', availability: 'available' })), default_parent_dir: null });
    vi.spyOn(value, 'projectOperations').mockResolvedValue({ items: [] });
    vi.spyOn(value, 'directory').mockImplementation(async scopeId => scopeId === 'chats' ? [] : [{ ...view, title: `会话 ${scopeId === a ? 'A' : 'B'}` }]);
    vi.spyOn(value, 'models').mockResolvedValue({ default_model_id: 'A', model_ids: ['A'] });
    vi.spyOn(value, 'sessions').mockResolvedValue(scope === 'chats' ? [] : [view]);
    vi.spyOn(value, 'prepare').mockResolvedValue(view);
    vi.spyOn(value, 'session').mockResolvedValue(view);
    vi.spyOn(value, 'subagents').mockResolvedValue([]);
    vi.spyOn(value, 'context').mockRejectedValue(new Error('unused'));
    vi.spyOn(value, 'backgroundTasks').mockResolvedValue({ items: [], active_count: 0, revision: 'empty', terminal_revision: 0, next_before: null });
    return value;
  }
  return { root: api('chats'), api, apis };
}
