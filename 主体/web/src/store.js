// 全局任务/事件流 store（zustand）。保留原 pinia 版的所有行为：
// - 任务状态经 SSE 推送，流断开时回查 /api/tasks/:id（E-39 / E-55）
// - watch_loop 的盯盘快照按 code 合并，watchTick 自增触发页面刷新
import { create } from 'zustand'
import { api, connectEvents } from './api'

const ACTIVE = ['queued', 'running']
const TERMINAL = ['done', 'error', 'cancelled']

export const useApp = create((set, get) => ({
  current: null,
  logs: [],
  logOpen: false,
  version: null,
  theme: typeof document !== 'undefined' && document.documentElement.classList.contains('light') ? 'light' : 'dark',
  persistedTheme: null,
  watchData: {},
  watchTick: 0,
  watchUpdatedAt: null,
  _watchTaskId: null,
  _es: null,
  _sseChecking: false,

  running: () => {
    const cur = get().current
    return !!(cur && ACTIVE.includes(cur.state))
  },
  pct: () => {
    const cur = get().current
    const p = cur?.progress
    if (!p || !p.n) return cur?.state === 'done' ? 100 : 0
    return Math.min(100, Math.round((p.i / p.n) * 100))
  },

  setLogOpen: (open) => set({ logOpen: open }),
  clearLogs: () => set({ logs: [] }),
  dismissTask: () => {
    const cur = get().current
    if (cur && !ACTIVE.includes(cur.state)) {
      get().detach()
      set({ current: null })
    }
  },
  setPersistedTheme: (theme) => set({ persistedTheme: theme === 'light' ? 'light' : 'dark' }),
  applyThemeDom: (theme) => {
    const next = theme === 'light' ? 'light' : 'dark'
    document.documentElement.classList.toggle('dark', next !== 'light')
    document.documentElement.classList.toggle('light', next === 'light')
    const meta = document.querySelector('meta[name="theme-color"]')
    if (meta) meta.setAttribute('content', next === 'light' ? '#f7f8fa' : '#0f141b')
    set({ theme: next })
  },

  async init() {
    try {
      const h = await api.get('/api/health')
      set({ version: h.version })
      try {
        const s = await api.get('/api/settings')
        get().applyThemeDom(s.theme)
        get().setPersistedTheme(s.theme)
      } catch (e) {
        console.error(e)
      }
    } catch (e) {
      console.error(e)
    }
    try {
      const r = await api.get('/api/tasks?current=true')
      if (r.current && ACTIVE.includes(r.current.state)) get().attach(r.current.id)
    } catch (e) {
      console.error(e)
    }
  },

  async start(job, args = {}, label = null) {
    const t = await api.post('/api/tasks', { job, args, label })
    if (job === 'watch_loop') {
      set({ watchData: {}, watchTick: 0, watchUpdatedAt: null, _watchTaskId: t.id })
    }
    get().attach(t.id)
    return t
  },

  attach(id) {
    get().detach()
    set({
      logs: [],
      current: { id, state: 'running', job: '', label: '', progress: { i: 0, n: 0, code: '' } },
    })
    const es = connectEvents(id, {
      onEvent: (ev) => get()._onEvent(ev),
      onEnd: (payload) => get()._onEnd(payload),
      onError: (_e, meta) => get()._onSseError(id, meta),
    })
    set({ _es: es })
  },

  async _onSseError(id, meta = {}) {
    if (get()._sseChecking || get().current?.id !== id) return
    set({ _sseChecking: true })
    try {
      const snap = await api.get(`/api/tasks/${id}`)
      if (get().current?.id !== id) return
      if (TERMINAL.includes(snap.state)) {
        set({ current: snap })
        get().detach()
        return
      }
      if (meta.closed || (meta.failures || 0) >= 5) {
        get().detach()
        set({ current: { ...snap, state: 'error', error: snap.error || '事件流连接中断' } })
      }
    } catch (e) {
      if (get().current?.id !== id) return
      if (e?.status === 404) {
        get().detach()
        set({ current: null })
        try {
          const r = await api.get('/api/tasks?current=true')
          if (r.current && ACTIVE.includes(r.current.state)) get().attach(r.current.id)
        } catch {
          /* 忽略 */
        }
        return
      }
      if (meta.closed || (meta.failures || 0) >= 3) {
        get().detach()
        set({ current: { ...get().current, state: 'error', error: '与服务连接断开，请检查服务状态' } })
      }
    } finally {
      set({ _sseChecking: false })
    }
  },

  _onEvent(ev) {
    const cur = get().current
    if (ev.type === 'state') {
      set({ current: { ...ev.data, id: ev.data.id || cur?.id } })
      if (ev.data?.job === 'watch_loop' && ev.data?.id && get()._watchTaskId !== ev.data.id) {
        set({ watchData: {}, watchTick: 0, watchUpdatedAt: null, _watchTaskId: ev.data.id })
      }
    } else if (ev.type === 'progress' || ev.type === 'phase' || ev.type === 'result') {
      if (!cur) return
      if (ev.type === 'progress') set({ current: { ...cur, progress: ev.data } })
      else if (ev.type === 'phase') set({ current: { ...cur, phase: ev.data } })
      else set({ current: { ...cur, result: ev.data } })
    } else if (ev.type === 'log') {
      const logs = get().logs.concat(ev.data.line)
      set({ logs: logs.length > 3000 ? logs.slice(logs.length - 3000) : logs })
    } else if (ev.type === 'watch' && ev.data && ev.data.code) {
      set({
        watchData: { ...get().watchData, [ev.data.code]: ev.data },
        watchTick: get().watchTick + 1,
        watchUpdatedAt: Date.now() / 1000,
      })
    }
  },

  _onEnd(payload) {
    if (get()._es) {
      get()._es.close()
      set({ _es: null })
    }
    const cur = get().current
    if (!cur) return
    // end 事件带真实终态：正常/报错/取消都可能是流结束的原因，不能一律当成 done（E-39）
    const state = payload && payload.state
    if (state && TERMINAL.includes(state)) {
      set({
        current: {
          ...cur,
          state,
          error: payload.error || cur.error || null,
          returncode: payload.returncode ?? cur.returncode,
        },
      })
    } else if (ACTIVE.includes(cur.state)) {
      set({ current: { ...cur, state: 'done' } })
    }
  },

  detach() {
    const es = get()._es
    if (es) {
      es.close()
      set({ _es: null })
    }
  },

  async cancel() {
    const cur = get().current
    if (!cur) return
    try {
      await api.post(`/api/tasks/${cur.id}/cancel`)
    } catch (e) {
      if (e?.status === 404) {
        get().detach()
        set({ current: null })
        return
      }
      throw e
    }
  },
}))

// 页面里用：running 是派生值，直接订阅 current 计算，避免 store 方法不触发渲染
export function useRunning() {
  return useApp((s) => !!(s.current && ACTIVE.includes(s.current.state)))
}

export function usePct() {
  return useApp((s) => {
    const p = s.current?.progress
    if (!p || !p.n) return s.current?.state === 'done' ? 100 : 0
    return Math.min(100, Math.round((p.i / p.n) * 100))
  })
}
