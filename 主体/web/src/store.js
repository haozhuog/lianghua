import { defineStore } from 'pinia'
import { api, connectEvents } from './api'

const ACTIVE = ['queued', 'running']

export const useApp = defineStore('app', {
  state: () => ({
    current: null,
    logs: [],
    logOpen: false,
    version: null,
    watchData: {},
    watchTick: 0,
    _es: null,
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
      this.attach(t.id)
      return t
    },
    attach(id) {
      this.detach()
      this.logs = []
      this.current = { id, state: 'running', job: '', label: '', progress: { i: 0, n: 0, code: '' } }
      this._es = connectEvents(id, {
        onEvent: (ev) => this._onEvent(ev),
        onEnd: () => this._onEnd(),
        onError: () => {},
      })
    },
    _onEvent(ev) {
      if (ev.type === 'state') {
        this.current = { ...ev.data, id: ev.data.id || this.current?.id }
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
    _onEnd() {
      if (this._es) {
        this._es.close()
        this._es = null
      }
      if (this.current && ACTIVE.includes(this.current.state)) this.current.state = 'done'
    },
    detach() {
      if (this._es) {
        this._es.close()
        this._es = null
      }
    },
    async cancel() {
      if (!this.current) return
      await api.post(`/api/tasks/${this.current.id}/cancel`)
    },
  },
})
