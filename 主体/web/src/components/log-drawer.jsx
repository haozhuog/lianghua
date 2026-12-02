import { useEffect, useMemo, useRef, useState } from 'react'
import { ArrowDown, Copy, Search, Trash2, X } from 'lucide-react'
import { toast } from 'sonner'
import { useApp } from '@/store'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { cn } from '@/lib/utils'

const ERR_RE = /⚠|警告|失败|error|Error|Traceback|异常/
const OK_RE = /✅|完成|成功|ok|OK/

export function LogDrawer() {
  const open = useApp((s) => s.logOpen)
  const setOpen = useApp((s) => s.setLogOpen)
  const logs = useApp((s) => s.logs)
  const clearLogs = useApp((s) => s.clearLogs)
  const [onlyAlert, setOnlyAlert] = useState(false)
  const [query, setQuery] = useState('')
  const [follow, setFollow] = useState(true)
  const boxRef = useRef(null)
  const bottomRef = useRef(null)

  const errCount = useMemo(() => logs.filter((l) => ERR_RE.test(l)).length, [logs])
  const visibleLogs = useMemo(() => {
    const q = query.trim().toLowerCase()
    return logs.filter((l) => {
      if (onlyAlert && !ERR_RE.test(l)) return false
      if (q && !l.toLowerCase().includes(q)) return false
      return true
    })
  }, [logs, onlyAlert, query])

  useEffect(() => {
    if (open && follow) bottomRef.current?.scrollIntoView({ block: 'end' })
  }, [visibleLogs.length, open, follow])

  const onScroll = () => {
    const el = boxRef.current
    if (!el) return
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 36
    if (nearBottom !== follow) setFollow(nearBottom)
  }

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(visibleLogs.join('\n'))
      toast.success('已复制')
    } catch {
      toast.error('复制失败')
    }
  }

  return (
    <Sheet open={open} onOpenChange={setOpen}>
      <SheetContent side="bottom" className="!h-[65dvh] min-h-[240px] gap-0 p-0 sm:!h-[50vh]">
        <SheetHeader className="flex-row flex-wrap items-center gap-2 border-b px-3 py-2.5 sm:px-4">
          <SheetTitle className="text-[13px]">运行日志</SheetTitle>
          <SheetDescription className="tnum text-[11px]">
            {visibleLogs.length === logs.length ? `${logs.length} 行` : `${visibleLogs.length} / ${logs.length} 行`}
          </SheetDescription>
          <div className="flex items-center gap-1 rounded-lg border bg-muted/40 p-0.5 sm:ml-2">
            <button
              type="button"
              onClick={() => setOnlyAlert(false)}
              className={cn(
                'rounded-md px-2 py-0.5 text-[11px] transition-colors',
                !onlyAlert ? 'bg-card font-medium text-foreground shadow-xs' : 'text-muted-foreground hover:text-foreground',
              )}
            >
              全部
            </button>
            <button
              type="button"
              onClick={() => setOnlyAlert(true)}
              className={cn(
                'rounded-md px-2 py-0.5 text-[11px] transition-colors',
                onlyAlert ? 'pill-up font-medium' : 'text-muted-foreground hover:text-foreground',
              )}
            >
              告警/错误{errCount > 0 ? ` (${errCount})` : ''}
            </button>
          </div>
          <div className="relative min-w-[120px] flex-1 sm:w-[180px] sm:flex-none">
            <Search className="pointer-events-none absolute top-1/2 left-2 size-3 -translate-y-1/2 text-muted-foreground" />
            <Input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="过滤关键词…"
              className="h-7 pr-6 pl-6 text-[11px]"
            />
            {query && (
              <button
                type="button"
                aria-label="清除过滤"
                onClick={() => setQuery('')}
                className="absolute top-1/2 right-1.5 -translate-y-1/2 text-muted-foreground hover:text-foreground"
              >
                <X className="size-3" />
              </button>
            )}
          </div>
          <span className="flex-1" />
          {!follow && (
            <Button
              variant="outline"
              size="xs"
              onClick={() => {
                setFollow(true)
                bottomRef.current?.scrollIntoView({ block: 'end' })
              }}
            >
              <ArrowDown /> 回到底部
            </Button>
          )}
          <Button variant="ghost" size="xs" onClick={copy} disabled={!visibleLogs.length}>
            <Copy /> 复制
          </Button>
          <Button variant="ghost" size="xs" onClick={clearLogs} disabled={!logs.length}>
            <Trash2 /> 清空
          </Button>
        </SheetHeader>
        <div
          ref={boxRef}
          onScroll={onScroll}
          className="scroll-thin flex-1 overflow-auto bg-input-bg px-4 py-2 font-mono text-[11px] leading-[1.65]"
        >
          {!visibleLogs.length && (
            <div className="py-10 text-center text-muted-foreground">
              {logs.length ? '没有匹配的日志行' : '暂无日志'}
            </div>
          )}
          {visibleLogs.map((line, i) => (
            <div
              key={i}
              className={
                ERR_RE.test(line)
                  ? 'whitespace-pre-wrap break-all text-up'
                  : OK_RE.test(line)
                    ? 'whitespace-pre-wrap break-all text-down'
                    : 'whitespace-pre-wrap break-all text-foreground/85'
              }
            >
              {line}
            </div>
          ))}
          <div ref={bottomRef} />
        </div>
      </SheetContent>
    </Sheet>
  )
}
