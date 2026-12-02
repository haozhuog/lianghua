import { useEffect, useMemo, useState } from 'react'
import { Copy, Play, RefreshCw, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import { api, err } from '@/api'
import { useApp, useRunning } from '@/store'
import { useConfirm } from '@/components/confirm'
import { useJobFinished } from '@/lib/hooks'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Sheet, SheetContent, SheetHeader, SheetTitle } from '@/components/ui/sheet'

const FIELD_LABEL = {
  status: '状态',
  next_run: '下次运行',
  last_run: '上次运行',
  last_result: '上次结果',
  task_to_run: '要运行的任务',
  schedule: '计划类型',
  start_time: '开始时间',
  days: '星期',
}
const TIME_PRESETS = ['15:10', '15:30', '15:40', '20:00']

export default function SchedulerPage() {
  const running = useRunning()
  const start = useApp((s) => s.start)
  const { confirm } = useConfirm()
  const [info, setInfo] = useState(null)
  const [time, setTime] = useState('15:40')
  const [logOpen, setLogOpen] = useState(false)

  const supported = !!info?.supported
  const registered = !!info?.registered
  const fieldRows = useMemo(() => Object.entries(info?.fields || {}).map(([k, v]) => ({ k, v })), [info])

  async function load() {
    try {
      const r = await api.get('/api/scheduler')
      setInfo(r)
      if (r?.daily_time) setTime(r.daily_time)
    } catch (e) {
      toast.error(err(e))
    }
  }

  useEffect(() => {
    load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useJobFinished(['daily'], async (job) => {
    if (job.state === 'done') toast.success('每日流程完成')
    else if (job.state === 'error') toast.error(job.error || '见日志')
    await load()
  })

  async function save() {
    try {
      const r = await api.post('/api/scheduler', { time })
      toast.success(r.message || '已注册')
      setInfo(r.scheduler)
    } catch (e) {
      toast.error(err(e))
    }
  }

  async function remove() {
    const ok = await confirm({
      title: '删除计划任务',
      description: `删除计划任务 ${info?.name || 'QuantPanel-Daily'}？`,
      confirmText: '删除',
      destructive: true,
    })
    if (!ok) return
    try {
      const r = await api.del('/api/scheduler')
      toast.success(r.message || '已删除')
      setInfo(r.scheduler)
    } catch (e) {
      toast.error(err(e))
    }
  }

  async function runNow() {
    try {
      await start('daily', {}, '立即执行每日流程')
    } catch (e) {
      toast.error(err(e))
    }
  }

  return (
    <div className="space-y-3">
      {info &&
        (!supported ? (
          <Alert>
            <AlertTitle>当前系统不支持计划任务自动注册</AlertTitle>
            <AlertDescription>
              {info.hint?.note || '开发态可用下方「立即执行」测试每日流程。'}
            </AlertDescription>
          </Alert>
        ) : info.backend === 'cron' && !registered ? (
          <Alert>
            <AlertTitle>Linux/macOS 使用 crontab 定时执行</AlertTitle>
            <AlertDescription>点击「注册」可直接写入，也可复制下方命令手动安装。</AlertDescription>
          </Alert>
        ) : info.stale ? (
          <Alert variant="destructive">
            <AlertTitle>程序文件夹被移动过，计划任务里的路径已失效</AlertTitle>
            <AlertDescription className="mono break-all">{info.command}</AlertDescription>
          </Alert>
        ) : null)}

      <div className="ledger-strip grid divide-y divide-border sm:grid-cols-2 xl:grid-cols-4 xl:divide-x xl:divide-y-0">
        <div className="ledger-cell">
          <div className="kpi-label">任务状态</div>
          <div className="kpi-value">
            {!supported ? (
              <Badge variant="outline">不支持</Badge>
            ) : registered ? (
              <Badge variant="outline" className={info.stale ? 'pill-warn border-transparent' : 'pill-down border-transparent'}>
                {info.stale ? '路径失效' : '已注册'}
              </Badge>
            ) : (
              <Badge variant="outline">未注册</Badge>
            )}
          </div>
          <div className="kpi-sub">
            {info?.name || 'QuantPanel-Daily'} · 每周一至周五 {time}
          </div>
        </div>
        <div className="ledger-cell">
          <div className="kpi-label">下次运行</div>
          <div className="kpi-value text-[17px]!">{info?.fields?.next_run || '-'}</div>
          <div className="kpi-sub">
            上次：{info?.fields?.last_run || '-'} · 结果 {info?.fields?.last_result || '-'}
          </div>
        </div>
        <div className="ledger-cell">
          <div className="kpi-label">执行程序</div>
          <div className="mono kpi-value text-[11.5px]! break-all">{info?.exe || '-'}</div>
          <div className="kpi-sub mono">{info?.command || '<exe> --job daily'}</div>
        </div>
        <div className="ledger-cell">
          <div className="kpi-label">最近日志</div>
          <div className="kpi-value text-[13px]!">{info?.last_log?.name || '暂无'}</div>
          <div className="kpi-sub">
            {info?.last_log ? `${info.last_log.lines} 行` : 'data/cache/daily_run_*.log'}
          </div>
          {info?.last_log && (
            <Button variant="link" size="xs" className="mt-1 h-auto p-0" onClick={() => setLogOpen(true)}>
              查看
            </Button>
          )}
        </div>
      </div>

      <div className="dossier-sheet p-4">
        <div className="section-title mb-2.5">
          注册 / 更新 <span className="extra">每日：抓数据 → 策略2 → 回填前向 → 持仓检查，失败推送告警</span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[12px] text-muted-foreground">每天时间</span>
          <Input type="time" value={time} onChange={(e) => setTime(e.target.value)} className="mono h-8 w-[140px]" />
          <div className="flex items-center gap-1">
            {TIME_PRESETS.map((p) => (
              <button
                key={p}
                type="button"
                onClick={() => setTime(p)}
                className={`mono rounded-md border px-2 py-1 text-[11px] transition-colors ${
                  time === p ? 'border-primary bg-primary/10 text-primary' : 'bg-muted/40 text-muted-foreground hover:text-foreground'
                }`}
              >
                {p}
              </button>
            ))}
          </div>
          <Button size="sm" disabled={!supported} onClick={save}>
            {registered ? '更新' : '注册'}
          </Button>
          <Button variant="outline" size="sm" className="text-destructive" disabled={!supported || !registered} onClick={remove}>
            <Trash2 className="size-3.5" /> 删除任务
          </Button>
          <Button variant="outline" size="sm" disabled={running} onClick={runNow}>
            <Play className="size-3.5" /> 立即执行每日流程
          </Button>
          <Button variant="ghost" size="sm" className="sm:ml-auto" onClick={load}>
            <RefreshCw className="size-3.5" /> 刷新
          </Button>
        </div>
        <p className="mt-2 text-[11.5px] leading-relaxed text-muted-foreground">
          {info?.hint?.note ||
            '计划任务由系统定时调度在后台启动 <程序> --job daily，不弹窗口；若电脑在设定时间关机不会自动补跑，可手动点「立即执行」。'}
        </p>
        {info?.hint?.commands?.length > 0 && info?.backend === 'cron' && (
          <div className="mt-2 flex items-start gap-2 rounded-lg border bg-muted/35 p-2">
            <pre className="mono flex-1 text-[11px] whitespace-pre-wrap break-all text-muted-foreground">
              {info.hint.commands.join('\n')}
            </pre>
            <Button
              variant="ghost"
              size="icon-xs"
              aria-label="复制命令"
              title="复制命令"
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(info.hint.commands.join('\n'))
                  toast.success('已复制')
                } catch {
                  toast.error('复制失败')
                }
              }}
            >
              <Copy className="size-3.5" />
            </Button>
          </div>
        )}
      </div>

      {supported && fieldRows.length > 0 && (
        <div className="dossier-sheet p-4">
          <div className="section-title mb-2">任务计划程序详情</div>
          <div className="grid gap-px overflow-hidden rounded-lg border bg-border sm:grid-cols-3">
            {fieldRows.map(({ k, v }) => (
              <div key={k} className="bg-card px-3 py-1.5">
                <div className="text-[10px] text-muted-foreground">{FIELD_LABEL[k] || k}</div>
                <div className="mono mt-0.5 text-[11.5px]">{String(v)}</div>
              </div>
            ))}
          </div>
        </div>
      )}

      <Sheet open={logOpen} onOpenChange={setLogOpen}>
        <SheetContent side="bottom" className="h-[55vh]">
          <SheetHeader>
            <SheetTitle>最近一次每日流程日志</SheetTitle>
          </SheetHeader>
          <div className="scroll-thin overflow-auto px-4 pb-4">
            <pre className="mono text-[11.5px] whitespace-pre-wrap">{(info?.last_log?.tail || []).join('\n')}</pre>
          </div>
        </SheetContent>
      </Sheet>
    </div>
  )
}
