import { createConversationSubmit } from './conversationSubmit';
import { useComposerImages } from './useComposerImages';
import { useConversationDrafts } from './useConversationDrafts';
import { useSessionCreation } from './useSessionCreation';
import { useEffect, useRef, useState } from 'react';import { ApiError, errorText, WebApi } from './api';
import { subscribeRun } from './runSubscription';
import type { ApprovalBatch, PermissionMode, RunView, SessionView, ThinkingOptions, ToolDecision } from './types';
import { useSessions } from './useSessions';
import { useConversationSync } from './useConversationSync';
import { useMessageHistory } from './useMessageHistory';
import { stopObservedSubagent } from './subagentControls';
export function useConversation(api: WebApi, active = true) {
  const activeRef = useRef(active); activeRef.current = active;
  const [models, setModels] = useState<string[]>([]);
  const [model, setModel] = useState('');
  const defaultModel = useRef('');
  const draftModelChoice = useRef<string | undefined>(undefined);
  const [thinkingOptions, setThinkingOptions] = useState<Record<string, ThinkingOptions>>({});
  const [session, setSession] = useState<SessionView | null>(null);
  const history = useMessageHistory(api);
  const messages = history.messages;
  const [run, setRun] = useState<RunView | null>(null);
  const [notice, setNotice] = useState('');
  const [lastSubmission, setLastSubmission] = useState<{ session_id: string } | null>(null);
  const [connection, setConnection] = useState<{ session_id: string; run_id: string; attempt: number; failed: boolean } | null>(null);
  const listing = useSessions(api, setNotice);
  const { sessions, refreshSessions } = listing;
  const [submitting, setSubmitting] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [changingModel, setChangingModel] = useState(false);
  const [selectingSession, setSelectingSession] = useState(false);
  const [recovering, setRecovering] = useState(false);
  const [changingControls, setChangingControls] = useState(false);
  const selectionGeneration = useRef(0);
  const controlsRevision = useRef(0);
  const approvalRevision = useRef(0);
  const selectionPending = useRef(false);
  const selectionRequest = useRef<AbortController | null>(null);
  const failedPreparation = useRef<string | null>(null);
  const selected = useRef<string>('new');
  const currentRun = useRef<RunView | null>(null);
  const draftState = useConversationDrafts(selected, api.scopeId);
  const { drafts, pending, draftRef, pendingRef, writeDraft, writePending } = draftState;
  const creation = useSessionCreation(api);
  const imageInputs = useComposerImages(api, selected, draftState);
  const stoppedMode = useRef<Record<string, boolean>>({});
  const busySend = useRef(false);
  const subscription = useRef<AbortController | null>(null);
  const pendingStop = useRef<string | null>(null);

  async function refreshSession(sid: string, signal?: AbortSignal): Promise<SessionView> {
    const revision = controlsRevision.current, generation = selectionGeneration.current, approvals = approvalRevision.current;
    const value = await api.session(sid, signal);
    if (!signal?.aborted && selected.current === sid && generation === selectionGeneration.current) {
      if (approvals !== approvalRevision.current) return refreshSession(sid, signal);
      statusSync.clear(sid);
      setSession(previous =>
      previous?.session_id === sid && revision !== controlsRevision.current ? {
        ...value, active_tools: previous.active_tools, permission_mode: previous.permission_mode,
        model_id: previous.model_id, thinking_level: previous.thinking_level,
      } : value);
      await history.synchronize({ ...value.history, messages: value.messages });
    }
    return value;
  }

  const statusSync=useConversationSync({ api, active, session, applySession, refreshSessions,
    canRefresh: resuming => !busySend.current && !selectionPending.current && !changingControls && !changingModel && !recovering && !submitting && (resuming || !(currentRun.current && !currentRun.current.done)),
    revision: () => JSON.stringify([selectionGeneration.current, controlsRevision.current, approvalRevision.current]),
    onModels: config => {
      imageInputs.configure(config);
      setModels(config.model_ids);
      setThinkingOptions(config.thinking_options ?? {});
      defaultModel.current = config.default_model_id;
      if (selected.current === 'new' && !creation.locked) {
        if (draftModelChoice.current && !config.model_ids.includes(draftModelChoice.current)) {
          draftModelChoice.current = undefined;
        }
        const next = draftModelChoice.current ?? config.default_model_id;
        const level = creation.controls.thinking_level;
        if (next !== model || level && level !== 'model_default' && !config.thinking_options?.[next]?.supported_levels.includes(level)) {
          creation.modelChanged();
        }
        setModel(next);
      }
    },
    onError: error => setNotice(errorText(error)), onClose: () => { subscription.current?.abort(); history.cancel(); },
  });

  function display(view: RunView, sid: string) {
    if (selected.current !== sid) return;
    currentRun.current = view;
    setRun(view);
    history.merge(view.messages);
    if (view.mode === 'compact') {
      setNotice(previous => previous === '正在准备压缩上下文…' ? '' : previous);
      if (view.status === 'failed') setNotice('上下文压缩失败，请查看错误详情后重试。');
      if (view.status === 'unconfirmed') setNotice('压缩结果尚未确认，请同步状态后核对。');
    }
    if (view.mode === 'compact' && view.status === 'completed' && view.compaction_result) {
      const status = view.compaction_result.status;
      setNotice(status === 'applied' ? '上下文已压缩，原任务不会自动继续。' : status === 'skipped' ?
        '当前暂无可压缩的早期对话，已保留全部上下文。' : '压缩未成功，原上下文已保留，可以继续对话或重试。');
    }
    setStopping(view.status === 'running' && (view.stop_requested === true || pendingStop.current === view.run_id));
    if (view.done) void imageInputs.refreshPending();
    if (view.status !== 'running') {
      setStopping(false);
      if (view.status === 'stopped') setNotice('已停止，保留内容可由你重新发送。');
    }
  }

  async function watch(runId: string, sid: string, initial?: RunView, resynchronize = false) {
    if (selected.current !== sid || !activeRef.current) return;
    subscription.current?.abort();
    const controller = new AbortController();
    subscription.current = controller;
    let attempts = 0;
    setConnection({ session_id: sid, run_id: runId, attempt: 0, failed: false });
    try {
      const confirmed = await subscribeRun({ api, runId, sessionId: sid, signal: controller.signal, initial, resynchronize,
        synchronize: () => refreshSession(sid, controller.signal),
        reconnecting: attempt => {
          attempts = attempt;
          if (!controller.signal.aborted && selected.current === sid)
            setConnection({ session_id: sid, run_id: runId, attempt, failed: false });
        },
        update: (view, event) => {
          if (controller.signal.aborted || selected.current !== sid) return;
          display(view, sid);
          setConnection(previous => previous?.attempt || previous?.failed ?
            { session_id: sid, run_id: runId, attempt: 0, failed: false } : previous);
          if (event?.event_type === 'approval_requested') {
            void refreshSession(sid, controller.signal).catch(error => {
              if (!controller.signal.aborted && selected.current === sid) setNotice(errorText(error));
            });
          }
          if (event && !event.source && event.event_type === 'control_delivered') setNotice('补充消息已加入本次上下文。');
        },
      });
      if (!controller.signal.aborted && confirmed) {
        await refreshSession(sid, controller.signal);
        await refreshSessions();
      }
    } catch (error) {
      if (!controller.signal.aborted && selected.current === sid) {
        if (error instanceof ApiError && error.code === 'run_not_found') {
          try {
            const latest = await api.session(sid, controller.signal);
            if (controller.signal.aborted || selected.current !== sid || !activeRef.current) return;
            if (latest.session_id === sid && latest.live?.run_id !== runId) {
              setConnection(null);
              setNotice('原运行的实时记录已过期，已同步当前会话。');
              applySession(latest);
              return;
            }
          }
          catch (readError) { console.warn('missing_run_session_read_failed', readError instanceof ApiError ? readError.code : 'unknown'); }
        }
        if (controller.signal.aborted || selected.current !== sid) return;
        console.warn('run_subscription_failed');
        setConnection({ session_id: sid, run_id: runId, attempt: attempts, failed: true });
        setNotice(errorText(error));
      }
    }
  }

  function applySession(value: SessionView, replace = false) {
    const id = value.session_id;
    statusSync.clear(id);
    selected.current = id;
    setSession(value);
    setModel(value.model_id);
    if (replace || history.sessionId !== id) history.open(id, undefined, { ...value.history, messages: value.messages });
    else void history.synchronize({ ...value.history, messages: value.messages });
    currentRun.current = value.live;
    setRun(value.live);
    setStopping(value.live?.status === 'running' && value.live.stop_requested === true);
    if (value.live?.status === 'stopped') {
      stoppedMode.current[id] = true;
      if (!(id in pendingRef.current)) writePending(value.live.retained ?? [], id);
    }
    if (value.live && !value.live.done) void watch(value.live.run_id, id, value.live);
  }

  async function selectSession(id: string) {
    if (busySend.current) return;
    subscription.current?.abort();
    history.cancel();
    setConnection(null);
    selectionRequest.current?.abort();
    const controller = new AbortController();
    selectionRequest.current = controller;
    const generation = ++selectionGeneration.current;
    const current = () => generation === selectionGeneration.current && !controller.signal.aborted;
    selectionPending.current = true;
    setSelectingSession(true);
    setNotice('');
    try {
      let value = await api.session(id, controller.signal);
      if (!current() || value.session_id !== id) return;
      const cold = value.recovery?.kind === 'unavailable' && value.recovery.reason === 'session_not_prepared';
      const retry = failedPreparation.current === id && value.history_ready === false && !value.recovery && value.can_run;
      if (activeRef.current && !value.busy && !value.active_run_id && (!value.live || value.live.done) &&
          !value.manual_review_required && (cold || retry)) {
        failedPreparation.current = id;
        value = await api.prepare(id, controller.signal);
        if (failedPreparation.current === id && value.history_ready !== false) failedPreparation.current = null;
      }
      if (!current() || value.session_id !== id) return;
      applySession(value, true);
      if (activeRef.current && (value.recovery?.kind === 'interrupted_execution' && value.recovery.actions.includes('continue') ||
          value.recovery?.kind === 'pending_approval' && value.recovery.actions.includes('restore_approval')))
        await recover(value);
    } catch (error) {
      if (generation === selectionGeneration.current) setNotice(errorText(error));
    } finally {
      if (generation === selectionGeneration.current) { selectionPending.current = false; setSelectingSession(false); }
    }
  }

  async function newSession() {
    if (busySend.current || selectionPending.current || creation.locked || !model) return;
    setNotice('');
    try {
      const fromSavedSession = selected.current !== 'new';
      if (fromSavedSession && !draftRef.current.new) writeDraft(draftRef.current[selected.current] ?? '', 'new');
      subscription.current?.abort(); history.reset(); selectionGeneration.current++; controlsRevision.current++;
      selected.current = 'new'; currentRun.current = null; setSession(null); setRun(null); setConnection(null); setStopping(false);
      if (fromSavedSession || !models.includes(model)) {
        draftModelChoice.current = undefined;
        creation.modelChanged();
        setModel(defaultModel.current);
      }
      await refreshSessions();
    } catch (error) { setNotice(errorText(error));  }
  }

  async function deleteSession(sid: string, reportFailure: (text: string) => void = setNotice) {
    if (busySend.current || selectionPending.current) {
      reportFailure('当前会话操作尚未完成，请稍后重试删除。');
      return false;
    }
    busySend.current = true;
    try {
      if (!await listing.deleteSession(sid, reportFailure)) return false;
      imageInputs.forget(sid); delete stoppedMode.current[sid];
      if (selected.current === sid) {
        subscription.current?.abort(); selectionGeneration.current++; controlsRevision.current++;
        selected.current = 'new'; currentRun.current = null;
        setSession(null); history.reset(); setRun(null); setStopping(false);
      }
      return true;
    } finally { busySend.current = false; }
  }

  async function recover(value: SessionView | null, action: 'continue' | 'restore_approval' =
      value?.recovery?.kind === 'pending_approval' ? 'restore_approval' : 'continue') {
    if (busySend.current || !value?.checkpoint_id || !value.recovery?.actions.includes(action)) return;
    const sid = value.session_id;
    busySend.current = true;
    setSubmitting(true);
    setRecovering(true);
    setNotice('');
    try {
      const ready = await api.recover(sid, value.checkpoint_id, action);
      if (selected.current === sid) {
        applySession(ready);
        stoppedMode.current[sid] = false;
        setNotice(action === 'restore_approval' ? '已恢复待审批批次，请核对后决定；工具尚未执行。' :
          '旧运行已结束。历史已保留，发送新消息后才会开始运行。');
      }
      try { await refreshSessions(); }
      catch { setNotice(action === 'restore_approval' ? '待审批已恢复，会话列表刷新未确认。请核对当前审批。' :
        '旧运行已结束。会话列表刷新未确认，可继续输入新消息。'); }
    } catch (error) {
      if (selected.current === sid) {
        setNotice(errorText(error));
        try { await refreshSession(sid); }
        catch { setNotice(errorText(error) + ' 当前历史刷新未确认，请重新选择会话。'); }
      }
    } finally {
      busySend.current = false;
      setSubmitting(false);
      setRecovering(false);
    }
  }

  async function selectModel(value: string) {
    if (busySend.current || changingModel || selectionPending.current || recovering || session?.recovery || (!session && creation.locked)) return;
    if (!statusSync.canUseModels()) return;
    if (!session) {
      creation.modelChanged();
      draftModelChoice.current = value;
      setModel(value);
      return;
    }
    const sid = session.session_id;
    creation.override(sid, { thinking_level: undefined });
    controlsRevision.current++;
    setChangingModel(true);
    try {
      await api.select(sid, value);
      if (selected.current !== sid) { await refreshSessions(); return; }
      setModel(value);
      controlsRevision.current++;
      setSession(previous => previous ? { ...previous, model_id: value, thinking_level: 'model_default' } : previous);
      setNotice('模型已切换，下一次模型调用生效。');
      try {
        if (!session.can_run) await refreshSession(sid);
        await refreshSessions();
      } catch { if (selected.current === sid) setNotice('模型已切换，会话状态刷新未确认。'); }
    } catch (error) {
      if (selected.current === sid) {
        setNotice(errorText(error));
        try {
          const actual = await api.session(sid);
          if (selected.current === sid) {
            controlsRevision.current++;
            setModel(actual.model_id);
            setSession(previous => previous?.session_id === sid ? { ...previous,
              model_id: actual.model_id, thinking_level: actual.thinking_level } : previous);
          }
        } catch { if (selected.current === sid) setNotice(errorText(error) + ' 当前模型刷新未确认，请重新打开会话核对。'); }
      }
    } finally { setChangingModel(false); }
  }

  async function changeControls(change: { active_tools: string[] } | { permission_mode: PermissionMode } | { thinking_level: string }) {
    if (busySend.current || selectionPending.current || recovering || session?.recovery || !model) return;
    if (!session) {
      try { creation.changeControls(change); } catch (error) { setNotice(errorText(error)); }
      return;
    }
    creation.override(session.session_id, change);
    busySend.current = true;
    controlsRevision.current++;
    setChangingControls(true);
    setNotice('');
    let sid = selected.current;
    try {
      const confirmed = 'active_tools' in change ? await api.selectTools(sid, change.active_tools) :
        'permission_mode' in change ? await api.selectPermissionMode(sid, change.permission_mode) :
        await api.selectThinking(sid, model, change.thinking_level);
      creation.acknowledge(sid, change);
      controlsRevision.current++;
      if (selected.current === sid) {
        setSession(previous => previous?.session_id === sid ? { ...previous, ...confirmed } : previous);
        setNotice('active_tools' in change ? '' : 'permission_mode' in change ?
          '权限模式已保存，下一批工具调用生效；当前审批保持原样。' : '推理强度已保存，下一次模型请求生效。');
      }
      try {
        if ('thinking_level' in change && session && !session.can_run) await refreshSession(sid);
        await refreshSessions();
      } catch { if (selected.current === sid) setNotice('选择已保存，会话状态刷新未确认。'); }
    } catch (error) {
      controlsRevision.current++;
      if (selected.current === sid) {
        setNotice(errorText(error) + (creation.hasPending(sid) ? ' 设置尚未确认，再次发送将继续保存所选设置。' : ''));
        try {
          const actual = await api.session(sid);
          if (selected.current === sid) {
            controlsRevision.current++;
            setSession(previous => previous?.session_id === sid ? {
              ...previous, active_tools: actual.active_tools, permission_mode: actual.permission_mode,
              model_id: actual.model_id, thinking_level: actual.thinking_level,
            } : previous);
            if ('thinking_level' in change) setModel(actual.model_id);
          }
        } catch { if (selected.current === sid) setNotice(errorText(error) + ' 当前选择刷新未确认，请重新打开会话核对。'); }
      }
    } finally { busySend.current = false; setChangingControls(false); }
  }

  const submission = createConversationSubmit({ stopping, setStopping, pendingStop, busySend, selectionPending, activeRef, model, session, selected, draftRef, pendingRef,
    currentRun, stoppedMode, writeDraft, writePending, setNotice, setSubmitting, setLastSubmission, setSession,
    creation, imageInputs, api, applySession, display, watch, refreshSessions, refreshSession, draftState });

  const stop = submission.stop;
  async function submit(followUp: boolean, retryUncertain = false) {
    if (statusSync.canUseModels()) await submission.submit(followUp, retryUncertain);
  }

  async function regenerate() {
    if (!statusSync.canUseModels() || busySend.current || !session?.can_run || !session.last_reply_id || selectionPending.current) return;
    if (!window.confirm('将重新执行最后一次任务。工作区文件不会回滚，工具可能再次执行。继续吗？')) return;
    const sid = session.session_id, generation = ++selectionGeneration.current;
    busySend.current = true; setSubmitting(true); subscription.current?.abort(); history.cancel();
    try {
      await api.regenerate(sid, session.last_reply_id, session.conversation_revision ?? 0);
      const value = await api.session(sid);
      if (generation === selectionGeneration.current && selected.current === sid) applySession(value, true);
      await refreshSessions();
    } catch (error) {
      if (selected.current === sid) {
        setNotice(errorText(error));
        try { const value = await api.session(sid); if (selected.current === sid) applySession(value, true); }
        catch { if (selected.current === sid) setNotice('重生成状态尚未确认，请重新选择会话核对。'); }
      }
    } finally { busySend.current = false; setSubmitting(false); }
  }

  async function compact() {
    if (!statusSync.canUseModels() || busySend.current || selectionPending.current || changingModel) return;
    const sid = selected.current;
    if (!session || !session.can_run || session.busy || currentRun.current?.status === 'running') {
      setNotice('压缩需要已有会话处于空闲状态，并先处理待审批或恢复事项。'); return;
    }
    busySend.current = true;
    setSubmitting(true);
    setNotice('正在准备压缩上下文…');
    const original = draftRef.current[sid] ?? '';
    try {
      const started = await api.compact(sid);
      if (original.trim() === '/compact' && draftRef.current[sid] === original) writeDraft('', sid);
      const value = await api.run(started.run_id);
      display(value, sid);
      void watch(started.run_id, sid, value);
      await refreshSessions();
    } catch (error) { if (selected.current === sid) setNotice(errorText(error)); }
    finally { busySend.current = false; setSubmitting(false); }
  }

  async function approve(batch: ApprovalBatch, decisions: ToolDecision[], remember: string[] = []) {
    if (busySend.current || selectionPending.current || !session) return;
    const sid = session.session_id;
    busySend.current = true;
    setSubmitting(true);
    setNotice('');
    try {
      const started = await api.approve(sid, batch, decisions, remember);
      // A receipt retires only this batch; execution and other approvals may still be pending.
      approvalRevision.current++; setSession(current => {
        if (current?.session_id !== sid) return current;
        const batches = current.approval_batches?.filter(item => item.approval_batch_id !== batch.approval_batch_id) ?? [];
        return { ...current, approval_batches: batches, pending_approval: batches.length > 0 };
      });
      if (started.kind === 'live_child') {
        await refreshSession(sid);
        return;
      }
      const value = await api.run(started.run_id);
      display(value, sid);
      void watch(started.run_id, sid, value);
      stoppedMode.current[sid] = false;
    } catch (error) {
      if (selected.current === sid) setNotice(errorText(error));
      try {
        await refreshSession(sid);
      } catch {
        if (selected.current === sid) setNotice(errorText(error) + ' 当前审批刷新未确认，请重新同步后核对。');
      }
    } finally { busySend.current = false; setSubmitting(false); }
  }

  async function stopAgent(agentPath: string, originRunId: string, agentRunId?: string, approvalBatchId?: string) {
    const sid = selected.current;
    try {
      if (!await stopObservedSubagent(api, currentRun.current, agentPath, originRunId, agentRunId, approvalBatchId)) return;
      if (selected.current === sid) setNotice('已请求停止该子任务，其他子任务继续。');
      await refreshSession(sid);
    } catch (error) { if (selected.current === sid) setNotice(errorText(error)); }
  }

  async function stopApproval(batch: ApprovalBatch) {
    if (batch.kind === 'live_child') return stopAgent(batch.agent_path, batch.origin_run_id, undefined, batch.approval_batch_id);
    if (busySend.current || selectionPending.current || !session) return;
    const sid = session.session_id;
    busySend.current = true;
    setSubmitting(true);
    try {
      const started = await api.stopApproval(sid, batch);
      approvalRevision.current++; setSession(current => {
        if (current?.session_id !== sid) return current;
        const batches = current.approval_batches?.filter(item => item.approval_batch_id !== batch.approval_batch_id) ?? [];
        return { ...current, approval_batches: batches, pending_approval: batches.length > 0 };
      });
      const value = await api.run(started.run_id);
      display(value, sid);
      void watch(started.run_id, sid, value);
      stoppedMode.current[sid] = true;
    } catch (error) { if (selected.current === sid) setNotice(errorText(error)); }
    finally { busySend.current = false; setSubmitting(false); }
  }
  const id = selected.current;
  return { imageInputs, models, model, thinkingOptions, sessions, session, messages, run, notice:statusSync.error||notice,
    materialInputs: { current: draftState.materialRef.current[id] ?? [], remove: (materialId: string) =>
      draftState.writeMaterials((draftState.materialRef.current[id] ?? []).filter(item => item.material_id !== materialId), id) },
    modelSync: statusSync.modelSync, modelFailure: statusSync.modelFailure, retryModels: statusSync.retryModels,
    statusSyncError:statusSync.error, lastSubmission, listing, creation,
    connection: connection?.session_id === id && connection.run_id === run?.run_id ? connection : null, submitting, stopping, changingModel, changingControls, selectingSession, recovering,
    history: { ...history.pagination, loadOlder: history.loadOlder, disabled: selectingSession },
    managingSessions: listing.managingSessions, updateSession: listing.updateSession, reorderSessions: listing.reorderSessions, deleteSession,
    draft: drafts[id] ?? '', pending: pending[id] ?? [], pendingMode: !!stoppedMode.current[id],
    retryImageSubmission: () => submit(false,true),
    setDraft: writeDraft, setPending: writePending, submit, compact, regenerate, stop, approve, stopAgent, stopApproval, selectSession, newSession, selectModel,
    selectThinking: (level: string) => changeControls({ thinking_level: level }),
    selectTools: (names: string[]) => changeControls({ active_tools: names }),
    selectPermissionMode: (mode: PermissionMode) => changeControls({ permission_mode: mode }),
    recover: (action?: 'continue' | 'restore_approval') => {
      if (!selectionPending.current) return recover(session, action);
    },
    reconnect: () => { const live = currentRun.current; if (live) void watch(live.run_id, selected.current, undefined, true); },
  };
}
