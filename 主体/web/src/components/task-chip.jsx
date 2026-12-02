import { Loader2, ScrollText, Square, X } from 'lucide-react'
import { useApp, usePct } from '@/store'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

const STATE = {
  queued: { text: '排队中', cls: 'pill-warn' },
  running: { text: '运行中', cls: 'pill-accent' },
  done: { text: '完成', cls: 'pill-down' },
  error: { text: '失败', cls: 'pill-up' },
  cancelled: { text: '已取消', cls: 'bg-muted text-muted-foreground border-transparent' },
}

export function TaskChip() {
  const current = useApp((s) => s.current)
  const pct = usePct()
  const cancel = useApp((s) => s.cancel)
  const dismissTask = useApp((s) => s.dismissTask)
  const setLogOpen = useApp((s) => s.setLogOpen)
  if (!current) return null
  const meta = STATE[current.state] || STATE.running
  const running = current.state === 'queued' || current.state === 'running'
  const p = current.progress
  const phase = typeof current.phase === 'string' ? current.phase : current.phase?.phase
  return (
    <div className="flex h-8 items-center gap-1.5 rounded-lg border bg-card px-2 shadow-[var(--card-shadow)]">
      <span className={cn('inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[11px] font-medium', meta.cls)}>
        {running && <Loader2 className="size-3 animate-spin" />}
        {meta.text}
      </span>
      <span className="hidden max-w-[180px] truncate text-[12px] text-foreground/90 md:inline">
        {current.label || current.job || '任务'}
        {running && phase ? ` · ${phase}` : ''}
      </span>
      {running && p?.n > 0 && (
        <span className="hidden items-center gap-1.5 lg:flex">
          <span className="h-1.5 w-20 overflow-hidden rounded-full bg-muted-foreground/20">
            <span className="block h-full rounded-full bg-primary transition-all" style={{ width: `${pct}%` }} />
          </span>
          <span className="tnum text-[10px] text-muted-foreground">
            {pct}% ({p.i}/{p.n}){p.code ? ` · ${p.code}` : ''}
          </span>
        </span>
      )}
      {current.error && current.state === 'error' && (
        <button
          type="button"
          onClick={() => setLogOpen(true)}
          className="hidden max-w-[200px] truncate text-left text-[11px] text-destructive underline-offset-2 hover:underline xl:inline"
          title={`${current.error}（点击查看日志）`}
        >
          {current.error}
        </button>
      )}
      <Button variant="ghost" size="icon-xs" aria-label="查看日志" className="text-muted-foreground" title="查看日志" onClick={() => setLogOpen(true)}>
        <ScrollText />
      </Button>
      {running ? (
        <Button
          variant="ghost"
          size="icon-xs"
          aria-label="取消任务"
          className="text-muted-foreground hover:text-destructive"
          title="取消任务"
          onClick={() => cancel().catch(() => {})}
        >
          <Square />
        </Button>
      ) : (
        <Button
          variant="ghost"
          size="icon-xs"
          aria-label="关闭任务提示"
          className="text-muted-foreground hover:text-foreground"
          title="关闭"
          onClick={dismissTask}
        >
          <X />
        </Button>
      )}
    </div>
  )
}
