/** Read discovery only: opening/recovering/executing remains an explicit action. */
import { useEffect, useRef, useState } from 'react';
import { ApiError, errorText, type WebApi } from './api';
import type { SessionView } from './types';
import { sessionSyncPollMs } from './uiSettings';

type Options = { api: WebApi; active: boolean; session: SessionView | null; canRefresh: (resuming?: boolean) => boolean; revision: () => string;
  applySession: (value: SessionView) => void; refreshSessions: (signal?: AbortSignal) => Promise<void>;
  onModels: (value: Awaited<ReturnType<WebApi['models']>>) => void;
  onError: (error: unknown) => void; onClose: () => void };
function facts(value: SessionView) {
  return JSON.stringify([value.conversation_revision, value.busy, value.can_run, value.model_id,
    value.thinking_level, value.permission_mode, value.active_tools, value.live?.run_id,
    value.live?.last_sequence, value.live?.done, value.pending_approval, value.execution_root_error]);
}
export function useConversationSync(options: Options) {
  const [failure,setFailure]=useState<{sessionId:string;message:string}|null>(null);
  const [modelFailure, setModelFailure] = useState('');
  const [modelSync, setModelSync] = useState<'reading' | 'failed' | 'ready'>('reading');
  const [loadedModelsRevision, setLoadedModelsRevision] = useState(0);
  const retryModels = useRef<() => void>(() => {});
  const awaitingPublication = useRef(false);
  const latest = useRef(options); latest.current = options;
  const resume = useRef(false);
  const modelsRevision = useRef(0);
  const api = options.api, id = options.session?.session_id, active = options.active;
  useEffect(() => {
    let disposed = false;
    const closed = latest.current.onClose;
    void latest.current.refreshSessions().catch(error => { if (!disposed) latest.current.onError(error); });
    return () => { disposed = true; closed(); };
  }, [api]);
  useEffect(() => {
    if (!active) return;
    let disposed = false;
    function readModels(event?: Event) {
      if (event?.type === 'naiyue:models-refreshed') awaitingPublication.current = true;
      setModelSync('reading');
      setModelFailure('');
      const revision = ++modelsRevision.current;
      void api.models().then(config => {
        if (disposed || revision !== modelsRevision.current) return;
        latest.current.onModels(config);
        awaitingPublication.current = false;
        setLoadedModelsRevision(revision);
        setModelSync('ready');
        window.dispatchEvent(new Event('naiyue:runtime-models-read'));
      }).catch(error => {
        if (disposed || revision !== modelsRevision.current) return;
        setModelSync('failed');
        if (awaitingPublication.current) {
          setModelFailure('配置已应用，模型列表读取失败。');
          window.dispatchEvent(new Event('naiyue:runtime-models-read-failed'));
        } else {
          setModelFailure(error instanceof ApiError && error.code === 'model_unavailable'
            ? '无法加载模型。请打开本机设置中的模型配置。' : errorText(error));
        }
      });
    }
    retryModels.current = readModels;
    readModels();
    window.addEventListener('naiyue:models-refreshed', readModels);
    window.addEventListener('focus', readModels);
    return () => {
      disposed = true;
      modelsRevision.current++;
      window.removeEventListener('naiyue:models-refreshed', readModels);
      window.removeEventListener('focus', readModels);
    };
  }, [api, active]);
  useEffect(() => {
    if (!active) { resume.current = true; latest.current.onClose(); return; }
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    let reading = false, publishQueued = false;
    const tick = async () => {
      reading = true;
      const refreshForPublish = publishQueued;
      publishQueued = false;
      let permanent = false;
      let readingStatus = false;
      try {
        if (refreshForPublish || document.visibilityState === 'visible') {
          const revision = latest.current.revision();
          if (id && latest.current.canRefresh(resume.current)) {
            readingStatus = true;
            const value = await api.session(id, controller.signal);
            readingStatus = false;
            if(!controller.signal.aborted)setFailure(null);
            const current = latest.current.session;
            if (!controller.signal.aborted && current?.session_id === id && latest.current.canRefresh(resume.current) &&
                revision === latest.current.revision() &&
                (value.conversation_revision ?? 0) >= (current.conversation_revision ?? 0) && (resume.current || facts(value) !== facts(current))) {
              latest.current.applySession(value);
              resume.current = false;
            }
          }
          if (!controller.signal.aborted) await latest.current.refreshSessions(controller.signal);
        }
      } catch (error) {
        if (!controller.signal.aborted) {
          if(readingStatus&&id){
            setFailure({sessionId:id,message:errorText(error)});
            console.warn('session_status_sync_failed',error instanceof ApiError?error.code:error instanceof Error?error.name:'unknown');
          }else latest.current.onError(error);
        }
        permanent = error instanceof ApiError && ['unauthorized', 'invalid_host', 'invalid_origin',
          'service_instance_mismatch', 'session_not_found'].includes(error.code);
      } finally {
        reading = false;
        if (!controller.signal.aborted && !permanent) {
          if (publishQueued) void tick();
          else timer = setTimeout(tick, sessionSyncPollMs);
        }
      }
    };
    const refreshStatus = () => {
      resume.current = true;
      publishQueued = true;
      clearTimeout(timer);
      if (!reading) void tick();
    };
    window.addEventListener('naiyue:models-refreshed', refreshStatus);
    if (resume.current) void tick();
    else timer = setTimeout(tick, sessionSyncPollMs);
    return () => {
      controller.abort(); clearTimeout(timer);
      window.removeEventListener('naiyue:models-refreshed', refreshStatus);
    };
  }, [api, id, active]);
  return { error:failure&&failure.sessionId===id?failure.message:'',
    modelSync, modelFailure, retryModels: () => retryModels.current(),
    canUseModels: () => active && modelSync === 'ready' && loadedModelsRevision === modelsRevision.current,
    clear:(sessionId:string)=>setFailure(current=>current?.sessionId===sessionId?null:current)};
}
