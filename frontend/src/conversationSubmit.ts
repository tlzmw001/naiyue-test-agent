import type { RefObject } from 'react';
import type { WebApi } from './api';
import { ApiError, errorText } from './api';
import type { SessionView, RunView } from './types';
import type { useSessionCreation } from './useSessionCreation';
import type { useComposerImages } from './useComposerImages';
import { wireImages, type FrozenImageRequest } from './imageTypes';
import type { useConversationDrafts } from './useConversationDrafts';

type Context = {
  stopping: boolean; setStopping: (value: boolean) => void; pendingStop: RefObject<string | null>;
  busySend: RefObject<boolean>; selectionPending: RefObject<boolean>; activeRef: RefObject<boolean>; model: string; session: SessionView | null;
  selected: RefObject<string>; draftRef: RefObject<Record<string,string>>; pendingRef: RefObject<Record<string,string[]>>;
  currentRun: RefObject<RunView | null>; stoppedMode: RefObject<Record<string,boolean>>;
  writeDraft: (value:string,id?:string)=>void; writePending: (value:string[],id?:string)=>void;
  setNotice: (value:string)=>void; setSubmitting:(value:boolean)=>void;
  setLastSubmission:(value:{session_id:string})=>void;
  setSession: (value:(previous:SessionView|null)=>SessionView|null)=>void;
  creation: ReturnType<typeof useSessionCreation>; imageInputs: ReturnType<typeof useComposerImages>; api: WebApi;
  applySession:(value:SessionView, selected?:boolean)=>void;
  display:(value:RunView,id:string)=>void; watch:(run:string,id:string,initial?:RunView)=>Promise<void>;
  refreshSessions:()=>Promise<void>; refreshSession:(id:string)=>Promise<SessionView>;
  draftState: ReturnType<typeof useConversationDrafts>;
};
export function createConversationSubmit(context:Context) {
  const { busySend,selectionPending,activeRef,model,session,selected,draftRef,pendingRef,currentRun,stoppedMode,
    writeDraft,writePending,setNotice,setSubmitting,setLastSubmission,setSession,creation,imageInputs,api,
    applySession,display,watch,refreshSessions,refreshSession,draftState } = context;
  const { stopping, setStopping, pendingStop } = context;
  async function stop() {
    const live = currentRun.current;
    const sid = selected.current;
    if (!live || live.status !== 'running' || stopping || pendingStop.current === live.run_id) return;
    const before = pendingRef.current[sid];
    setStopping(true);
    pendingStop.current = live.run_id;
    try {
      const receipt = await api.control(live.run_id, 'stop');
      stoppedMode.current[sid] = true;
      writePending([...receipt.retained, ...(pendingRef.current[sid] ?? [])], sid);
      if (selected.current === sid && currentRun.current?.run_id === live.run_id) {
        if (currentRun.current.status === 'running') display({ ...currentRun.current, stop_requested: true }, sid);
        setNotice(currentRun.current?.status === 'running'
        ? '已请求停止，正在等待执行和保存收尾。' : '停止请求已接受，保留内容可由你重新发送。');
      }
    } catch (error) {
      const current = () => activeRef.current && selected.current === sid && currentRun.current?.run_id === live.run_id;
      if (!current()) return;
      setNotice(errorText(error));
      try {
        const latest = await api.session(sid);
        if (!current() || latest.session_id !== sid) return;
        const run = latest.live;
        if (run?.run_id === live.run_id && (run.stop_requested || run.status === 'stopped')) {
          stoppedMode.current[sid] = true;
          if (pendingRef.current[sid] === before) writePending([...(run.retained ?? []), ...(before ?? [])], sid);
          if (!run.done && currentRun.current?.status === 'running') display({ ...currentRun.current, stop_requested: true }, sid);
          setNotice(run.done ? '已停止，保留内容可由你重新发送。' : '已请求停止，正在等待执行和保存收尾。');
        }
        if (run?.run_id !== live.run_id || run.done) applySession(latest);
      } catch (readError) {
        console.warn('stop_status_read_failed', readError instanceof ApiError ? readError.code : 'unknown');
      }
    } finally {
      if (pendingStop.current === live.run_id) pendingStop.current = null;
      const current = currentRun.current;
      if (selected.current === sid && current?.run_id === live.run_id)
        setStopping(current.status === 'running' && current.stop_requested === true);
    }
  }

  async function submit(followUp: boolean, retryUncertain = false) {
    if (busySend.current || selectionPending.current || !activeRef.current || !model) return;
    if (session?.recovery) { setNotice('当前仅可查看已保存历史。'); return; }
    const key = selected.current;
    const frozen = retryUncertain ? imageInputs.uncertain : undefined;
    if (imageInputs.uncertain && !retryUncertain) { setNotice('上次发送结果尚未确认，请先核对原请求。新输入已保留。'); return; }
    if (retryUncertain && !frozen) return;
    if (frozen && (frozen.sessionId !== key || frozen.scopeId !== api.scopeId || frozen.instanceId !== api.instanceId)) {
      setNotice('请切回原会话核对这次发送。'); return;
    }
    const text = frozen?.draftText ?? draftRef.current[key] ?? '';
    const draftRevision = frozen?.draftRevision ?? draftState.textRevision(key);
    const queued = pendingRef.current[key] ?? [];
    const attached = frozen?.images ?? imageInputs.ref.current[key] ?? [];
    const materials = frozen?.materialRefs ?? draftState.materialRef.current[key] ?? [];
    if (imageInputs.reading) return;
    if (attached.length && !frozen && !imageInputs.supports(model)) { setNotice('当前模型不支持或尚未确认支持图片，请切换模型或移除图片。'); return; }
    const live = currentRun.current;
    if (!frozen && live && pendingStop.current === live.run_id) {
      setNotice('正在核对停止结果，输入已保留。');
      return;
    }
    if (materials.length) {
      setNotice('旧分析材料已停用。请移除材料标签，保存云端产物后在主会话继续处理。'); return;
    }
    if (!frozen && stoppedMode.current[key] && live?.status === 'running') {
      if (attached.length) { setNotice('上一轮正在停止，图片已保留在输入框。'); return; }
      if (text.trim()) { writePending([...queued, text], key); writeDraft('', key); }
      setNotice('上一轮正在停止，内容已保留待发送。');
      return;
    }
    const combined = frozen ? frozen.text : stoppedMode.current[key] ? [...queued, text].filter(Boolean).join('\n\n') : text;
    if (!combined.trim() && !attached.length) return;
    if (combined.length > 32768) { setNotice('待发送内容过长，请编辑后分批提交。'); return; }
    busySend.current = true;
    setSubmitting(true);
    setNotice('');
    let sid = key;
    let request: FrozenImageRequest | undefined = frozen;
    let confirmedRun: string | undefined;
    function settleAccepted(accepted: FrozenImageRequest) {
      imageInputs.settle(sid, accepted.requestId);
      const sent = new Set(accepted.images.map(image => image.client_id));
      if (sent.size) imageInputs.write((imageInputs.ref.current[sid] ?? []).filter(image => !sent.has(image.client_id)), sid);
      if (draftState.textRevision(sid) === accepted.draftRevision) writeDraft('', sid);
      if (accepted.kind === 'message' && pendingRef.current[sid] === accepted.queued) writePending([], sid);
      void imageInputs.refreshPending();
    }
    async function syncAfterReceipt() {
      // A replay confirms delivery, but the session may already be running a later turn.
      if (!activeRef.current || selected.current !== sid) return;
      try {
        const latest = await api.session(sid);
        if (latest.session_id !== sid) throw new ApiError('run_observation_unavailable');
        if (!activeRef.current || selected.current !== sid) return;
        const current = currentRun.current;
        if (current && !current.done && current.run_id === latest.live?.run_id && !latest.live.done) return;
        if (confirmedRun && latest.live?.run_id === confirmedRun) stoppedMode.current[sid] = false;
        applySession(latest);
      } catch (error) {
        console.warn('receipt_session_read_failed', error instanceof ApiError ? error.code : 'unknown');
        if (selected.current === sid) setNotice('原消息已接收，当前会话状态读取失败，请重新选择会话核对。');
      }
    }
    try {
      if (key === 'new') {
        const value = await creation.prepare(model, progress => {
          if (sid === 'new') {
            sid = progress.session_id; imageInputs.move('new', sid); applySession(progress, true);
          } else if (selected.current === sid) setSession(() => progress);
        });
        sid = value.session_id;
        if(selected.current===sid)applySession(value);

      }
      if (!activeRef.current || selected.current !== sid) return;
      const configured = await creation.configure(sid);
      if (configured) setSession(previous => previous?.session_id === sid ? { ...previous, ...configured } : previous);
      if (!activeRef.current || selected.current !== sid) return;
      request ??= imageInputs.freeze({ requestId: crypto.randomUUID(), sessionId: sid, scopeId: api.scopeId, instanceId: api.instanceId,
        kind: live?.status === 'running' && !live.done ? followUp ? 'follow_up' : 'steering' : 'message',
        runId: live?.status === 'running' && !live.done ? live.run_id : undefined,
        text: combined, draftText: text, draftRevision, queued: pendingRef.current[sid],
        images: attached, revision: session?.conversation_revision });
      const pendingIds = [...new Set(request.images.flatMap(image => image.pendingId ? [image.pendingId] : []))];
      if (request.kind !== 'message') {
        const receipt = await api.control(request.runId!, request.kind, request.text, 'root', undefined, undefined,
          wireImages(request.images), pendingIds, request.requestId);
        if (receipt.accepted !== true) throw new ApiError('request_result_unconfirmed');
        setNotice(request.kind === 'follow_up' ? 'Follow-up 已排队，将在自然结束后处理。' : '补充消息已排队。');
      } else {
        const started = attached.length
          ? await api.start(sid, request.text, request.requestId, request.revision, wireImages(attached), pendingIds)
          : await api.start(sid, request.text, request.requestId, request.revision);
        if (!started.run_id || started.session_id !== sid) throw new ApiError('run_observation_unavailable');
        confirmedRun = started.run_id;
        if (!retryUncertain) stoppedMode.current[sid] = false;
      }
      setLastSubmission({ session_id: sid });
      settleAccepted(request);
      if (confirmedRun && retryUncertain) {
        await syncAfterReceipt();
      } else if (confirmedRun && activeRef.current && selected.current === sid) {
        const value = await api.run(confirmedRun);
        if (value.session_id !== sid || value.run_id !== confirmedRun) throw new ApiError('run_observation_unavailable');
        if (selected.current === sid) currentRun.current = value;
        display(value, sid);
        void watch(confirmedRun, sid, value);
      }
      void refreshSessions().catch(error=>{
        console.warn('submitted_session_list_refresh_failed',error instanceof ApiError?error.code:error instanceof Error?error.name:'unknown');
      });
    } catch (error) {
      if (request && error instanceof ApiError) {
        if (error.code === 'request_result_expired') {
          settleAccepted(request);
          setNotice(errorText(error));
          await syncAfterReceipt();
          return;
        } else if (!retryUncertain && ['invalid_request','image_input_invalid','image_input_format_unsupported','image_input_too_large','image_input_pixel_limit','model_image_input_unsupported','image_input_busy','pending_image_limit','pending_image_invalid','session_busy','stale_run','run_capacity_exceeded','request_window_full','request_too_large',
          'cloud_material_not_found','cloud_material_unavailable','cloud_material_identity_mismatch','cloud_material_budget','cloud_material_binary','cloud_materials_unavailable'].includes(error.code)) imageInputs.settle(sid, request.requestId);
      }
      console.warn('conversation_submit_failed', error instanceof ApiError ? error.code : error instanceof Error ? error.name : 'unknown');
      if (confirmedRun) {
        setNotice('消息已接收，运行详情读取失败。正在核对原运行。');
        void watch(confirmedRun, sid);
      } else {
        setNotice(errorText(error) + (creation.hasPending(sid) ? ' 设置尚未确认，再次发送将继续保存所选设置。' : ''));
      }
      if (sid !== 'new') try { await refreshSession(sid); } catch { console.warn('submitted_session_refresh_failed'); }
    }
    finally { busySend.current = false; setSubmitting(false); }
  }

  return { submit, stop };
}
