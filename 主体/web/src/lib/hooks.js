import { useEffect, useRef } from 'react'
import { useApp } from '@/store'

const TERMINAL = ['done', 'error', 'cancelled']

// 监听当前任务到达终态：只在 id+state 变化时触发一次，页面首次挂载不补触发旧任务。
// 按 id 去重，避免同一任务先 done、后因 SSE 兜底改成 error 时重复回调。
export function useJobFinished(jobs, handler) {
  const id = useApp((s) => s.current?.id)
  const state = useApp((s) => s.current?.state)
  const job = useApp((s) => s.current?.job)
  const handlerRef = useRef(handler)
  handlerRef.current = handler
  const handled = useRef(new Set())
  const prev = useRef(id ? `${id}:${state}` : '')
  const key = jobs.join('|')

  useEffect(() => {
    if (!id || !state) return
    const sig = `${id}:${state}`
    if (sig === prev.current) return
    prev.current = sig
    if (!key.split('|').includes(job)) return
    if (!TERMINAL.includes(state)) return
    if (handled.current.has(id)) return
    handled.current.add(id)
    handlerRef.current(useApp.getState().current)
  }, [id, state, job, key])
}
