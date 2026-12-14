import LocalSettingsMenu, { type OpenLocalSettings } from './LocalSettingsMenu';
import { Fragment, useEffect, useId, useRef, useState } from 'react';
import type { PointerEvent as ReactPointerEvent } from 'react';
import type { ReactNode } from 'react';
import type { RunView, SessionRow, SessionView } from '../types';
import { Chevron, Icon } from './Icons';
import SessionMenu from './SessionMenu';
import SessionSearch from './SessionSearch';
import SessionIndicators from './SessionIndicators';
import SidebarResizeHandle from './SidebarResizeHandle';
import styles from '../App.module.css';
import sidebar from './Sidebar.module.css';

const dateLabels = ['今天', '昨天', '近7天', '更早', '未来日期', '日期未知'];
function dateBucket(row: SessionRow, now: Date) {
  const date = new Date(row.updated_at);
  if (!Number.isFinite(date.getTime())) return 5;
  const days = (Date.UTC(now.getFullYear(), now.getMonth(), now.getDate()) - Date.UTC(date.getFullYear(), date.getMonth(), date.getDate())) / 86400000;
  return days < 0 ? 4 : days === 0 ? 0 : days === 1 ? 1 : days < 7 ? 2 : 3;
}

export default function Sidebar({ rows, selected, open, disabled, managing, onNew, onSelect, onClose, update, remove, reorder, navigation, scopeName, scopeId = 'chats', loading, failure, retry, currentSession, currentRun, openLocalSettings }: {
  rows: SessionRow[]; selected?: string; open: boolean; disabled: boolean;
  onNew: () => void; onSelect: (id: string) => void; onClose: () => void;
  managing: boolean; update: (id: string, change: { title?: string; pinned?: boolean }) => Promise<boolean>;
  remove: (id: string, reportFailure: (text: string) => void) => Promise<boolean>; reorder: (ids: string[]) => Promise<boolean>;
  navigation?: (current: ReactNode) => ReactNode; scopeName?: string; scopeId?: string;
  loading?: boolean; failure?: string; retry?: () => void;
  openLocalSettings?: OpenLocalSettings;
  currentSession?: SessionView; currentRun?: RunView | null;
}) {
  const [menu, setMenu] = useState<{ row: SessionRow; x: number; y: number } | null>(null);
  const [dragged, setDragged] = useState<string | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const [searching, setSearching] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const [view, setView] = useState<'manual' | 'date'>(() => {
    try { return localStorage.getItem('naiyue.session-view') === 'date' ? 'date' : 'manual'; }
    catch { console.warn('session_view_preference_read_failed'); return 'manual'; }
  });
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    if (view !== 'date') return;
    const next = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
    const timer = window.setTimeout(() => setNow(new Date()), Math.max(0, next.getTime() - Date.now()));
    return () => window.clearTimeout(timer);
  }, [view, now]);
  const listId = useId();
  const list = useRef<HTMLDivElement>(null);
  const origin = useRef<HTMLElement | null>(null);
  const searchOrigin = useRef<HTMLElement | null>(null);
  const newButton = useRef<HTMLButtonElement>(null);
  const gesture = useRef<{ id: string; x: number; y: number; active: boolean; ended: boolean; target: HTMLElement | null } | null>(null);
  useEffect(() => {
    if (!menu && !searching && origin.current) (origin.current.isConnected ? origin.current : newButton.current)?.focus();
  }, [menu]);
  function cancelDrag() {
    gesture.current = null; setDragged(null); setOver(null);
  }
  function openSearch() {
    if (searching) return;
    searchOrigin.current = menu ? origin.current : document.activeElement as HTMLElement | null;
    setMenu(null); setSearching(true); cancelDrag();
  }
  useEffect(() => {
    const shortcut = (event: KeyboardEvent) => {
      if (event.key.toLowerCase() === 'k' && (event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey && !event.isComposing) {
        // 有模态层（原生 top layer 或自绘 aria-modal）时全局搜索不介入，避免开在模态之后；
        // 普通非模态浮层（操作菜单）不阻断，保持从菜单打开搜索并收起菜单的原语义。
        if (searching || document.querySelector('dialog[open], [aria-modal="true"]')) return;
        event.preventDefault(); openSearch();
      }
    };
    window.addEventListener('keydown', shortcut);
    return () => window.removeEventListener('keydown', shortcut);
  }, [menu, searching]);
  useEffect(() => {
    if (!open) return;
    const escape = (event: KeyboardEvent) => {
      // 更上层弹层（原生模态、搜索、操作菜单）先处理 Escape；本监听只负责关闭抽屉。
      if (event.key !== 'Escape' || event.defaultPrevented || document.querySelector('dialog[open]')) return;
      if (menu || searching) return;
      event.preventDefault(); onClose();
    };
    window.addEventListener('keydown', escape);
    return () => window.removeEventListener('keydown', escape);
  }, [open, menu, searching, onClose]);
  function title(row: SessionRow) {
    return row.title ?? new Date(row.updated_at).toLocaleString('zh-CN', {
      month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  }
  function closeMenu() {
    setMenu(null);
  }
  function openMenu(row: SessionRow, x: number, y: number, element: HTMLElement) {
    if (disabled || managing) return;
    origin.current = element;
    gesture.current = null;
    setMenu({ row, x: Math.max(8, Math.min(x, window.innerWidth - 204)), y: Math.max(8, Math.min(y, window.innerHeight - 270)) });
  }
  function ordered(id: string, target: string | null, pinned: boolean) {
    if (view !== 'manual') return Promise.resolve(false);
    const source = rows.find(row => row.session_id === id);
    if (!source || !!source.pinned !== pinned || id === target) return Promise.resolve(false);
    const ids = rows.filter(row => row.session_id !== id).map(row => row.session_id);
    const at = target ? ids.indexOf(target) : pinned ? rows.filter(row => row.pinned && row.session_id !== id).length : ids.length;
    ids.splice(at, 0, id);
    if (ids.every((value, index) => value === rows[index].session_id)) return Promise.resolve(true);
    return reorder(ids);
  }
  const unavailable = disabled || managing;
  function pointerMove(event: ReactPointerEvent<HTMLDivElement>) {
    const current = gesture.current;
    if (!current || current.ended || unavailable || view !== 'manual') return;
    if (!current.active && Math.hypot(event.clientX - current.x, event.clientY - current.y) < 6) return;
    if (!current.active) { current.active = true; event.currentTarget.setPointerCapture?.(event.pointerId); setDragged(current.id); }
    event.preventDefault();
    current.target = document.elementFromPoint(event.clientX, event.clientY)?.closest<HTMLElement>('[data-session-id], [data-session-end]') ?? null;
    if (current.target?.closest('[data-session-scope]') !== list.current) current.target = null;
    setOver(current.target?.dataset.sessionId ?? null);
  }
  function pointerUp(event: ReactPointerEvent<HTMLDivElement>) {
    const current = gesture.current;
    if (!current?.active || current.ended || view !== 'manual') { gesture.current = null; return; }
    current.ended = true; event.preventDefault();
    const target = current.target?.closest('[data-session-scope]') === list.current ? current.target : null;
    if (!unavailable && target?.dataset.sessionId) {
      const row = rows.find(item => item.session_id === target.dataset.sessionId);
      if (row) void ordered(current.id, row.session_id, !!row.pinned);
    } else if (!unavailable && target?.dataset.sessionEnd) void ordered(current.id, null, target.dataset.sessionEnd === 'true');
    setDragged(null); setOver(null);
  }
  return <>
    {open && <button className={styles.backdrop} aria-label="关闭会话栏" onClick={onClose} />}
    <aside className={`${styles.sidebar} ${sidebar.root} ${open ? styles.sidebarOpen : ''}`} aria-label="会话导航" data-collapsed={collapsed}>
      <div className={`${styles.brand} ${sidebar.brand}`}><span className={`${styles.brandMark} ${sidebar.brandMark}`}>N</span><span className={sidebar.label}>Naiyue</span>
        <button type="button" className={sidebar.fold} aria-label={collapsed ? '展开侧栏' : '收起侧栏'}
          title={collapsed ? '展开侧栏' : '收起侧栏'} aria-expanded={!collapsed} aria-controls={listId}
          onClick={event => {
            origin.current = event.currentTarget; event.currentTarget.focus();
            setMenu(null); cancelDrag(); setCollapsed(value => !value);
          }}><Chevron direction={collapsed ? 'right' : 'left'} /></button>
        <button className={`${styles.iconButton} ${styles.mobileOnly}`} aria-label="关闭导航" onClick={onClose}><Icon name="close" /></button>
      </div>
      <button type="button" className={sidebar.search} aria-label="搜索会话" title="搜索会话 (⌘ / Ctrl K)" aria-keyshortcuts="Meta+K Control+K"
        onClick={openSearch}><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
          <circle cx="10.5" cy="10.5" r="6.5" /><path d="m16 16 4 4" /></svg><span className={sidebar.label}>{scopeName ? '搜索当前范围' : '搜索会话'}</span><kbd>⌘ / Ctrl K</kbd></button>
      <button ref={newButton} className={`${styles.newChat} ${sidebar.newChat}`} aria-label="新建会话"
        onClick={onNew} disabled={unavailable} title={scopeName ? `在${scopeName}中新建会话` : '新建会话'}><Icon name="plus" /><span className={sidebar.label}>新建会话</span></button>
      <nav id={listId} className={`${styles.sessionList} ${sidebar.sessions}`}>
        {(navigation ?? (current => current))(<div ref={list} data-session-scope={scopeId}>
        {failure ? <p className={styles.emptyHistory} role="status">{failure} <button className={styles.syncButton} onClick={retry}>重试会话目录</button></p> :
          !rows.length && <p className={styles.emptyHistory} role={loading ? 'status' : undefined}>{loading ? '正在读取会话…' : '还没有历史会话'}</p>}
        {[true, false].map(pinned => {
          const group = rows.filter(row => !!row.pinned === pinned);
          if (!pinned && view === 'date') group.sort((a, b) => dateBucket(a, now) - dateBucket(b, now) || Date.parse(b.updated_at) - Date.parse(a.updated_at));
          if (!group.length) return null;
          return <section key={String(pinned)} role="group" aria-label={pinned ? '已置顶会话' : '普通会话'}>
            <div className={`${styles.sidebarLabel} ${sidebar.groupHeading}`}><span>{pinned ? '已置顶' : '最近会话'}</span>
              {!pinned && <button type="button" aria-label={view === 'date' ? '切换到手动顺序' : '按日期分组会话'} onClick={() => {
                cancelDrag(); const next = view === 'date' ? 'manual' : 'date'; setView(next); setNow(new Date());
                try { localStorage.setItem('naiyue.session-view', next); }
                catch { console.warn('session_view_preference_write_failed'); }
              }}>{view === 'date' ? '手动顺序' : '按日期'}</button>}
            </div>
            {!pinned && view === 'date' && <p className={sidebar.dateHint}>日期视图仅浏览，切回手动顺序可拖动。</p>}
            {group.map((row, index) => <Fragment key={row.session_id}>
              {!pinned && view === 'date' && (index === 0 || dateBucket(group[index - 1], now) !== dateBucket(row, now)) &&
                <h3 className={sidebar.dateHeading}>{dateLabels[dateBucket(row, now)]}</h3>}
              <div className={`${sidebar.row} ${over === row.session_id ? sidebar.over : ''}`}
              data-session-id={row.session_id} data-dragging={dragged === row.session_id}
              onPointerDown={event => {
                if (unavailable || view !== 'manual' || event.button !== 0 || event.pointerType === 'touch' || (event.target as Element).closest('[aria-haspopup="menu"]')) return;
                gesture.current = { id: row.session_id, x: event.clientX, y: event.clientY, active: false, ended: false, target: null };
              }} onPointerMove={pointerMove} onPointerUp={pointerUp}
              onPointerCancel={cancelDrag}
              onDragStart={event => event.preventDefault()}
              onClickCapture={event => { if (gesture.current?.ended) { event.preventDefault(); event.stopPropagation(); gesture.current = null; } }}
              onKeyDownCapture={() => { gesture.current = null; }}>
              <button disabled={unavailable} aria-current={selected === row.session_id ? 'true' : undefined}
                aria-describedby={`${listId}-${row.session_id}-facts`}
                aria-label={`${title(row)} ${row.model_id}`}
                title={`${title(row)} · ${row.model_id}`}
                className={`${styles.sessionButton} ${sidebar.select} ${selected === row.session_id ? styles.selected : ''}`}
                onClick={() => { setMenu(null); onSelect(row.session_id); }}
                onContextMenu={event => { if (!unavailable) { event.preventDefault(); openMenu(row, event.clientX, event.clientY, event.currentTarget); } }}
                onKeyDown={event => { if (event.key === 'ContextMenu' || event.shiftKey && event.key === 'F10') {
                  event.preventDefault(); const box = event.currentTarget.getBoundingClientRect(); openMenu(row, box.left + 24, box.bottom, event.currentTarget);
                } }}>
                <span className={`${styles.sessionTitle} ${sidebar.heading}`}>
                  {row.pinned ? <span className={sidebar.pin} role="img" aria-label="已置顶" title="已置顶"><Icon name="pin" /></span> : <Icon name="chat" />}
                  <span className={sidebar.summary}><span className={sidebar.title}>{title(row)}</span>
                    <SessionIndicators id={`${listId}-${row.session_id}-facts`} row={row} currentSession={currentSession} currentRun={currentRun} />
                  </span></span>
              </button>
              <button type="button" className={sidebar.more} disabled={unavailable} aria-label={`${row.title ?? `未命名会话 ${row.session_id.slice(0, 8)}`}的更多操作`}
                aria-haspopup="menu" onClick={event => { const box = event.currentTarget.getBoundingClientRect(); openMenu(row, box.right - 188, box.bottom, event.currentTarget); }}>⋯</button>
            </div></Fragment>)}
            {dragged && !!rows.find(row => row.session_id === dragged)?.pinned === pinned &&
              <div className={sidebar.dropEnd} data-session-end={String(pinned)}>拖到这里移至组末尾</div>}
          </section>;
        })}</div>)}
      </nav>
      {openLocalSettings && <div className={sidebar.footer}><LocalSettingsMenu open={openLocalSettings} /></div>}
      {!collapsed && <SidebarResizeHandle side="navigation" />}
    </aside>
    {menu && <SessionMenu key={menu.row.session_id} row={menu.row} title={title(menu.row)} x={menu.x} y={menu.y}
      busy={managing} close={closeMenu}
      update={change => update(menu.row.session_id, change)} remove={report => remove(menu.row.session_id, report)} />}
    {searching && <SessionSearch rows={rows} title={title} disabled={unavailable} restoreTarget={searchOrigin.current}
      select={onSelect} close={() => setSearching(false)} />}
  </>;
}
