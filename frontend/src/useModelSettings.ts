import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ApiError, errorText, type WebApi } from './api';
import type { Action, Command, SaveResult, Snapshot, TestResult } from './modelSettingsApi';
import { sessionSyncPollMs } from './uiSettings';

type Identity = { instanceId: string; requestId: string; action: Action };
type Pending = Identity & { phase: 'submitting' | 'checking' };
type Feedback = { message?: string; error?: string; code?: string; reason?: string; test?: TestResult; target?: string; editor?: symbol };
const storageKey = 'naiyue.model-settings.pending';

function writePending(value?: Identity) {
  try {
    if (value) {
      const { action, requestId, instanceId } = value;
      sessionStorage.setItem(storageKey, JSON.stringify({ action, requestId, instanceId }));
    } else sessionStorage.removeItem(storageKey);
  } catch { console.warn('model_settings_receipt_storage_failed'); }
}
function readPending(): Identity | undefined {
  try {
    const value = JSON.parse(sessionStorage.getItem(storageKey) ?? 'null');
    if (typeof value?.instanceId === 'string' && typeof value.requestId === 'string' && /^[0-9a-f-]{36}$/.test(value.requestId) &&
        (value.action === 'test' || value.action === 'save')) return value;
  } catch { console.warn('model_settings_receipt_read_failed'); }
}

const errors: Record<string, string> = {
  model_config_invalid: '模型配置无效，请检查配置文件或表单字段。',
  model_config_unreadable: '无法读取模型配置文件。',
  model_config_too_large: '模型配置超过本机服务的读取上限。',
  model_config_write_failed: '无法写入模型配置文件，请检查权限和文件占用。',
  model_config_refresh_failed: '无法刷新模型配置，请检查配置文件后重试。',
  model_config_refresh_busy: '有会话或后台记忆任务正在运行，请结束后再试。',
  model_config_conflict: '磁盘配置已变化，请重新读取后再编辑。',
  service_instance_mismatch: '本机服务已重启，请重新连接。',
};
const reasons: Record<string, string> = {
  provider_url_invalid: '检查根地址及协议。',
  provider_key_required: '请输入此地址的 API Key。',
  model_id_conflict: '本机模型 ID 已存在。',
  provider_id_conflict: '连接 ID 已存在。',
  model_api_invalid: '检查接口协议。',
  thinking_levels_invalid: '检查推理档位和默认值。',
  compaction_limit_invalid: '压缩摘要上限必须在最大输出和压缩预留范围内。',
  shared_tool_stream_conflict: '请先从关联模型移除工具流式设置，再清空连接地址。',
  referenced_model_missing: '请检查 settings.toml 中引用的模型 ID。',
  model_construction_failed: '无法初始化此模型客户端，请检查连接和请求设置。',
};
function feedbackFor(error: unknown): Feedback {
  if (!(error instanceof ApiError)) return { error: errorText(error) };
  return { code: error.code, reason: error.reason, error: [errors[error.code] ?? errorText(error), reasons[error.reason ?? '']].filter(Boolean).join(' ') };
}
function unknown(action: Action) {
  return action === 'save' ? '无法确认保存结果，请重新读取配置。'
    : '无法确认测试结果。原请求可能已计费，请核对后再主动测试。';
}

export function useModelSettings(root: WebApi, instanceId: string, open: boolean) {
  const api = useMemo(() => root.modelSettings(), [root]);
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [readError, setReadError] = useState('');
  const [feedback, setFeedback] = useState<Feedback>({});
  const [pending, setPending] = useState<Pending>();
  const [reloading, setReloading] = useState(false);
  const [runtimeFailed, setRuntimeFailed] = useState(false);
  const owned = useRef<Pending | undefined>(undefined);
  const loading = useRef(false);
  const readOwner = useRef<AbortController | undefined>(undefined);
  const current = useRef({ open, instanceId });
  current.current = { open, instanceId };
  const probe = useRef<{ target?: string; editor?: symbol } | undefined>(undefined);

  const read = useCallback(async (expected?: string, published = false) => {
    readOwner.current?.abort();
    const controller = new AbortController();
    readOwner.current = controller;
    setSnapshot(undefined);
    setReadError('');
    try {
      const value = await api.read(controller.signal);
      if (controller.signal.aborted) return;
      setSnapshot(value);
      if (expected && value.revision !== expected) {
        setFeedback({ message: '保存已生效。配置随后又发生变化，已显示重新读取的版本。' });
      }
    } catch (error) {
      if (!controller.signal.aborted) {
        setSnapshot(undefined);
        setReadError(published ? '已应用配置，读取文件快照失败。请重新读取。' : feedbackFor(error).error ?? '');
      }
    }
  }, [api]);

  useEffect(() => {
    if (!open) return;
    if (!owned.current) {
      const saved = readPending();
      if (saved && saved.instanceId === instanceId) {
        const operation = { ...saved, phase: 'checking' as const };
        owned.current = operation;
        setPending(operation);
      } else if (saved) {
        writePending();
        setFeedback({ error: unknown(saved.action), code: 'service_instance_mismatch' });
      }
    }
    void read();
    return () => { readOwner.current?.abort(); };
  }, [api, instanceId, open, read]);

  const broadcast = useCallback(() => {
    setRuntimeFailed(false);
    window.dispatchEvent(new Event('naiyue:models-refreshed'));
  }, []);
  useEffect(() => {
    const failed = () => setRuntimeFailed(true);
    const ready = () => setRuntimeFailed(false);
    window.addEventListener('naiyue:runtime-models-read-failed', failed);
    window.addEventListener('naiyue:runtime-models-read', ready);
    return () => {
      window.removeEventListener('naiyue:runtime-models-read-failed', failed);
      window.removeEventListener('naiyue:runtime-models-read', ready);
    };
  }, []);

  const complete = useCallback((op: Identity, result?: SaveResult | TestResult, problem?: Feedback) => {
    if (owned.current?.requestId !== op.requestId) return;
    owned.current = undefined;
    setPending(undefined);
    writePending();
    if (current.current.instanceId !== op.instanceId) {
      setFeedback({ error: unknown(op.action), code: 'service_instance_mismatch' });
      return;
    }
    if (!result) { setFeedback(problem ?? { error: unknown(op.action) }); return; }
    if ('applied' in result) {
      setFeedback({ message: result.warning ? '配置已应用，磁盘持久性尚未确认。' : '配置已保存并生效。' });
      broadcast();
      if (current.current.open) void read(result.revision, true);
    } else setFeedback({ test: result, ...probe.current });
  }, [broadcast, read]);

  useEffect(() => {
    if (!pending) return;
    if (pending.instanceId !== instanceId) { complete(pending); return; }
    if (pending.phase !== 'checking') return;
    if (!open) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function lookup(operation: Pending) {
      try {
        const receipt = await api.lookup(operation.action, operation.requestId, controller.signal);
        if (controller.signal.aborted) return;
        if (receipt.request_id !== operation.requestId) { complete(operation); return; }
        if (receipt.state === 'running') timer = setTimeout(() => void lookup(operation), sessionSyncPollMs);
        else complete(operation, receipt.result, receipt.error && feedbackFor(new ApiError(receipt.error.code, receipt.error.reason)));
      } catch (error) {
        if (controller.signal.aborted) return;
        if (error instanceof ApiError && ['model_config_request_not_found', 'service_instance_mismatch', 'unauthorized'].includes(error.code)) {
          complete(operation, undefined, { error: unknown(operation.action), code: error.code });
        } else {
          setFeedback({ error: unknown(operation.action) });
          timer = setTimeout(() => void lookup(operation), sessionSyncPollMs);
        }
      }
    }
    void lookup(pending);
    return () => { controller.abort(); clearTimeout(timer); };
  }, [api, complete, instanceId, open, pending]);

  async function submit(action: Action, command: Command, test?: { target: string; editor: symbol }) {
    if (owned.current || loading.current) return;
    probe.current = test;
    const operation: Pending = { action, requestId: crypto.randomUUID(), instanceId, phase: 'submitting' };
    owned.current = operation;
    setPending(operation); setFeedback({});
    writePending(operation);
    try {
      const result = await api.submit(action, operation.requestId, command);
      if (result.request_id === operation.requestId) { complete(operation, result); return; }
    } catch (error) {
      if (error instanceof ApiError && !['http_failed', 'command_result_unavailable', 'operation_failed',
        'request_result_unconfirmed'].includes(error.code)) {
        complete(operation, undefined, feedbackFor(error));
        return;
      }
    }
    if (current.current.instanceId !== instanceId) { complete(operation); return; }
    const checking: Pending = { ...operation, phase: 'checking' };
    owned.current = checking;
    setPending(checking);
  }

  async function reload() {
    if (owned.current || loading.current) return;
    loading.current = true; setReloading(true); setFeedback({});
    try {
      await root.refreshModels();
      broadcast();
      setFeedback({ message: '模型配置已刷新。' });
      if (current.current.open && current.current.instanceId === instanceId) await read(undefined, true);
    } catch (error) {
      if (current.current.instanceId === instanceId) setFeedback(feedbackFor(error));
    } finally { loading.current = false; setReloading(false); }
  }
  return { snapshot, readError, feedback, pending, busy: !!pending || reloading, reloading, runtimeFailed,
    read, reload, submit, rereadRuntime: broadcast, clearFeedback: () => setFeedback({}) };
}
