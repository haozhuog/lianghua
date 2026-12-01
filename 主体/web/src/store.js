import { defineStore } from 'pinia'
import { api, connectEvents } from './api'

const ACTIVE = ['queued', 'running']
const TERMINAL = ['done', 'error', 'cancelled']

export const useApp = defineStore('app', {
  state: () => ({
    current: null,
    logs: [],
    logOpen: false,
    version: null,
    watchData: {},
    watchTick: 0,
    _watchTaskId: null,
    _es: null,
    _sseChecking: false,
  }),
  getters: {
    running: (s) => !!(s.current && ACTIVE.includes(s.current.state)),
    pct: (s) => {
      const p = s.current?.progress
      if (!p || !p.n) return s.current?.state === 'done' ? 100 : 0
      return Math.min(100, Math.round((p.i / p.n) * 100))
    },
  },
  actions: {
    async init() {
      try {
        const h = await api.get('/api/health')
        this.version = h.version
        try {
          const s = await api.get('/api/settings')
          document.documentElement.classList.toggle('dark', s.theme !== 'light')
          document.documentElement.classList.toggle('light', s.theme === 'light')
        } catch (e) {
          console.error(e)
        }
      } catch (e) {
        console.error(e)
      }
      try {
        const r = await api.get('/api/tasks?current=true')
        if (r.current && ACTIVE.includes(r.current.state)) this.attach(r.current.id)
      } catch (e) {
        console.error(e)
      }
    },
    async start(job, args = {}, label = null) {
      const t = await api.post('/api/tasks', { job, args, label })
      if (job === 'watch_loop') {
        this.watchData = {}
        this.watchTick = 0
        this._watchTaskId = t.id
      }
      this.attach(t.id)
      return t
    },
    attach(id) {
      this.detach()
      this.logs = []
      this.current = { id, state: 'running', job: '', label: '', progress: { i: 0, n: 0, code: '' } }
      this._es = connectEvents(id, {
        onEvent: (ev) => this._onEvent(ev),
        onEnd: (payload) => this._onEnd(payload),
        onError: (_e, meta) => this._onSseError(id, meta),
      })
    },
    async _onSseError(id, meta = {}) {
      if (this._sseChecking || this.current?.id !== id) return
      this._sseChecking = true
      try {
        const snap = await api.get(`/api/tasks/${id}`)
        if (this.current?.id !== id) return
        if (TERMINAL.includes(snap.state)) {
          this.current = snap
          this.detach()
          return
        }
        if (meta.closed || (meta.failures || 0) >= 5) {
          this.detach()
          this.current = { ...snap, state: 'error', error: snap.error || '事件流连接中断' }
        }
      } catch (e) {
        if (this.current?.id !== id) return
        if (e?.status === 404) {
          this.detach()
          this.current = null
          try {
            const r = await api.get('/api/tasks?current=true')
            if (r.current && ACTIVE.includes(r.current.state)) this.attach(r.current.id)
          } catch {}
          return
        }
        if (meta.closed || (meta.failures || 0) >= 3) {
          this.detach()
          this.current = { ...this.current, state: 'error', error: '与服务连接断开，请检查服务状态' }
        }
      } finally {
        this._sseChecking = false
      }
    },
    _onEvent(ev) {
      if (ev.type === 'state') {
        this.current = { ...ev.data, id: ev.data.id || this.current?.id }
        if (ev.data?.job === 'watch_loop' && ev.data?.id && this._watchTaskId !== ev.data.id) {
          this.watchData = {}
          this.watchTick = 0
          this._watchTaskId = ev.data.id
        }
      } else if (ev.type === 'progress' || ev.type === 'phase' || ev.type === 'result') {
        if (!this.current) return
        if (ev.type === 'progress') this.current.progress = ev.data
        else if (ev.type === 'phase') this.current.phase = ev.data
        else this.current.result = ev.data
      } else if (ev.type === 'log') {
        this.logs.push(ev.data.line)
        if (this.logs.length > 3000) this.logs.splice(0, this.logs.length - 3000)
      } else if (ev.type === 'watch' && ev.data && ev.data.code) {
        this.watchData = { ...this.watchData, [ev.data.code]: ev.data }
        this.watchTick++
      }
    },
    _onEnd(payload) {
      if (this._es) {
        this._es.close()
        this._es = null
      }
      if (!this.current) return
      // end 事件带真实终态：正常/报错/取消都可能是流结束的原因，不能一律当成 done（E-39）
      const state = payload && payload.state
      if (state && TERMINAL.includes(state)) {
        this.current = {
          ...this.current,
          state,
          error: payload.error || this.current.error || null,
          returncode: payload.returncode ?? this.current.returncode,
        }
      } else if (ACTIVE.includes(this.current.state)) {
        this.current.state = 'done'
      }
    },
    detach() {
      if (this._es) {
        this._es.close()
        this._es = null
      }
    },
    async cancel() {
      if (!this.current) return
      try {
        await api.post(`/api/tasks/${this.current.id}/cancel`)
      } catch (e) {
        if (e?.status === 404) {
          this.detach()
          this.current = null
          return
        }
        throw e
      }
    },
  },
})
