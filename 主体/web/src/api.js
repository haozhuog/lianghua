// E-55：写接口需要 X-CSRF-Token。启动时向 /api/csrf 取一次并缓存；
// token 失效（403）时单飞重新取一次再重试，避免并发请求同时打爆 /api/csrf。
let csrfToken = ''
let csrfPromise = null

async function ensureCsrf(force = false) {
  if (!force && csrfToken) return csrfToken
  if (!csrfPromise) {
    if (force) csrfToken = ''
    csrfPromise = fetch('/api/csrf', { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        csrfToken = (d && d.csrf) || ''
        return csrfToken
      })
      .catch(() => '')
      .finally(() => {
        csrfPromise = null
      })
  }
  return csrfPromise
}

async function request(method, url, body, retried = false) {
  const opt = { method, headers: { 'Content-Type': 'application/json' } }
  let usedToken = ''
  if (method !== 'GET' && method !== 'HEAD') {
    usedToken = await ensureCsrf()
    if (usedToken) opt.headers['X-CSRF-Token'] = usedToken
  }
  if (body !== undefined) opt.body = JSON.stringify(body)
  const r = await fetch(url, opt)
  const text = await r.text()
  let data = null
  try {
    data = text ? JSON.parse(text) : null
  } catch {
    data = text
  }
  if (!r.ok) {
    // token 过期（服务重启）→ 单飞刷新一次再重试
    if (r.status === 403 && !retried && /CSRF/i.test(String((data && data.detail) || ''))) {
      await ensureCsrf(!csrfToken || csrfToken === usedToken)
      return request(method, url, body, true)
    }
    const msg = (data && data.detail) || (typeof data === 'string' && data) || `HTTP ${r.status}`
    const e = new Error(msg)
    e.status = r.status
    throw e
  }
  return data
}

export const api = {
  get: (url) => request('GET', url),
  post: (url, body = {}) => request('POST', url, body),
  put: (url, body = {}) => request('PUT', url, body),
  del: (url) => request('DELETE', url),
}

/** 订阅任务事件（SSE）：回放 + 实时，服务端发 `event: end` 时关闭 */
export function connectEvents(taskId, { onEvent, onEnd, onError }) {
  const es = new EventSource(`/api/tasks/${taskId}/events`)
  let failures = 0
  es.onopen = () => {
    failures = 0
  }
  es.onmessage = (e) => {
    failures = 0
    try {
      onEvent(JSON.parse(e.data))
    } catch (err) {
      console.warn('bad event', e.data, err)
    }
  }
  es.addEventListener('end', (e) => {
    failures = 0
    es.close()
    let payload = null
    try {
      payload = e && e.data ? JSON.parse(e.data) : null
    } catch {
      payload = null
    }
    onEnd && onEnd(payload)
  })
  es.onerror = (e) => {
    failures += 1
    const closed = typeof EventSource !== 'undefined' && es.readyState === EventSource.CLOSED
    onError && onError(e, { failures, closed })
  }
  return es
}

export function fmtSize(n) {
  if (n == null) return '-'
  if (n < 1024) return `${n} B`
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`
  return `${(n / 1024 ** 3).toFixed(2)} GB`
}

export function fmtPct(v, digits = 2) {
  if (v == null || Number.isNaN(Number(v))) return '-'
  const n = Number(v)
  return `${n > 0 ? '+' : ''}${n.toFixed(digits)}%`
}

export function fmtNum(v, digits = 3) {
  if (v == null || Number.isNaN(Number(v))) return '-'
  return Number(v).toFixed(digits)
}

export function fmtTime(ts) {
  if (!ts) return '-'
  const d = new Date(ts * 1000)
  const p = (x) => String(x).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}

export function today() {
  const d = new Date()
  const p = (x) => String(x).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

export function err(e) {
  return e?.response?.data?.detail || e?.message || String(e)
}

// E-53：赔率有两套口径，展示时标出来，避免把策略1/策略2 的赔率混着比
export const ODDS_LABELS = {
  s1_2atr_stop_4atr_target: '策略1 · 2ATR止损/4ATR目标',
  s2_atr_clamped_net: '策略2 · 扣双边佣金',
}

export function oddsLabel(basis) {
  return ODDS_LABELS[basis] || basis || ''
}
