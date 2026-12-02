import { useEffect, useMemo, useState } from 'react'
import { RefreshCw, Search, X } from 'lucide-react'
import { toast } from 'sonner'
import { api, err, fmtNum, fmtPct } from '@/api'
import { useApp, useRunning } from '@/store'
import { DataTable } from '@/components/data-table'
import { KlineDialog } from '@/components/kline-dialog'
import { RiskLadder } from '@/components/risk-ladder'
import { useJobFinished } from '@/lib/hooks'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { cn } from '@/lib/utils'

const STATUS_LABEL = { open: '未平仓', stopped: '止损', targeted: '止盈', timeout: '超时', abandoned: '已放弃' }
const STATUS_TONE = {
  open: 'border-transparent bg-muted text-muted-foreground',
  stopped: 'pill-up border-transparent',
  targeted: 'pill-down border-transparent',
  timeout: 'pill-warn border-transparent',
  abandoned: 'border-transparent bg-muted/60 text-muted-foreground',
}
const HORIZONS = ['1d', '3d', '5d', '10d', '20d']

function extraText(extra) {
  if (!extra) return '-'
  if (typeof extra === 'string') return extra
  if (typeof extra === 'object') {
    if (extra.reason) return String(extra.reason)
    if (extra.note) return String(extra.note)
    return Object.entries(extra).map(([k, v]) => `${k}:${v}`).join(' · ')
  }
  return String(extra)
}

function Kpi({ label, value, sub, tone, right }) {
  return (
    <div className="ledger-cell min-w-0">
      <div className="flex flex-wrap items-center justify-between gap-1">
        <div className="kpi-label whitespace-nowrap">{label}</div>
        {right}
      </div>
      <div className={`kpi-value ${tone || ''}`}>{value}</div>
      <div className="kpi-sub">{sub}</div>
    </div>
  )
}

export default function ForwardPage() {
  const running = useRunning()
  const start = useApp((s) => s.start)
  const [stats, setStats] = useState(null)
  const [records, setRecords] = useState({ signals: {}, updated: null })
  const [filter, setFilter] = useState('all')
  const [sideFilter, setSideFilter] = useState('all')
  const [search, setSearch] = useState('')
  const [horizon, setHorizon] = useState('5d')
  const [klineRow, setKlineRow] = useState(null)

  const allRows = useMemo(() => {
    const sig = records.signals || {}
    const out = []
    Object.keys(sig)
      .sort()
      .reverse()
      .forEach((day) => {
        ;(sig[day] || []).forEach((r, i) => out.push({ ...r, _key: `${day}-${i}`, _idx: i }))
      })
    return out
  }, [records])

  const counts = useMemo(() => {
    const c = { all: allRows.length, open: 0, targeted: 0, stopped: 0, timeout: 0, abandoned: 0 }
    for (const r of allRows) {
      if (r.status && c[r.status] !== undefined) c[r.status]++
    }
    return c
  }, [allRows])

  const rows = useMemo(() => {
    const q = search.trim().toLowerCase()
    return allRows.filter((r) => {
      if (filter !== 'all' && r.status !== filter) return false
      if (sideFilter !== 'all' && r.side !== sideFilter) return false
      if (q && !String(r.code || '').toLowerCase().includes(q) && !(r.name || '').toLowerCase().includes(q)) return false
      return true
    })
  }, [allRows, filter, sideFilter, search])

  async function load() {
    try {
      const s = await api.get('/api/forward/stats')
      setRecords({ signals: s.records || {}, updated: s.updated })
      const next = { ...s }
      delete next.records
      setStats(next)
    } catch (e) {
      toast.error(err(e))
    }
  }

  useEffect(() => {
    load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useJobFinished(['forward_fill', 'strategy2'], async (job) => {
    if (job.state === 'done' && job.job === 'forward_fill') toast.success('回填完成')
    if (job.state === 'error') toast.error(job.error || '见日志')
    await load()
  })

  async function fill() {
    try {
      await start('forward_fill', {}, '回填前向收益')
    } catch (e) {
      toast.error(err(e))
    }
  }

  const avgH = stats?.[`avg_${horizon}`]
  const nH = stats?.[`n_${horizon}`] ?? 0

  const columns = [
    { key: 'date', label: '日期', width: 96, className: 'mono', sortable: true },
    { key: 'code', label: '代码', width: 74, className: 'mono', sortable: true },
    { key: 'name', label: '名称', width: 104, render: (r) => <span className="block max-w-[110px] truncate">{r.name || '-'}</span>, title: (r) => r.name },
    {
      key: 'side',
      label: '池',
      width: 58,
      render: (r) => (
        <Badge variant="outline" className={r.side === 'rec' ? 'pill-up border-transparent' : 'pill-accent border-transparent'}>
          {r.side === 'rec' ? '推荐' : '观察'}
        </Badge>
      ),
    },
    { key: 'entry', label: '入场', width: 72, align: 'right', render: (r) => <span className="mono">{fmtNum(r.entry)}</span> },
    {
      key: 'stop',
      label: '风控区间',
      width: 148,
      render: (r) => <RiskLadder stop={r.stop} price={r.entry} target={r.target} variant="compact" />,
    },
    {
      key: 'status',
      label: '状态',
      width: 78,
      render: (r) => (
        <Badge variant="outline" className={STATUS_TONE[r.status] || STATUS_TONE.open}>
          {STATUS_LABEL[r.status] || r.status || '-'}
        </Badge>
      ),
    },
    {
      key: 'ret_pct',
      label: '收益',
      width: 88,
      align: 'right',
      sortable: true,
      render: (r) => (
        <span className={`mono ${r.ret_pct == null ? 'text-muted-foreground' : r.ret_pct >= 0 ? 'up' : 'down'}`}>
          {fmtPct(r.ret_pct)}
        </span>
      ),
    },
    { key: 'closed_day', label: '平仓日', width: 96, className: 'mono' },
    {
      key: 'filled',
      label: 'N 日回填',
      render: (r) => {
        const entries = Object.entries(r.filled || {})
        if (!entries.length) return <span className="text-muted-foreground">-</span>
        return (
          <div className="flex flex-wrap gap-1">
            {entries.map(([k, v]) => {
              const ret = typeof v === 'object' && v ? v.ret_pct : v
              const num = Number(ret)
              return (
                <span key={k} className="tnum rounded border bg-muted/40 px-1 py-px text-[10px]">
                  <span className="text-muted-foreground">{k}d:</span>
                  <span className={Number.isFinite(num) ? (num >= 0 ? 'up' : 'down') : ''}>
                    {typeof v === 'object' && v ? fmtPct(v.ret_pct) : v}
                  </span>
                </span>
              )
            })}
          </div>
        )
      },
    },
    {
      key: 'extra',
      label: '计划',
      render: (r) => (
        <span className="block max-w-[240px] truncate text-[11px] text-muted-foreground" title={extraText(r.extra)}>
          {extraText(r.extra)}
        </span>
      ),
    },
  ]

  return (
    <div className="space-y-4">
      <div className="ledger-strip grid grid-cols-2 divide-y divide-border xl:grid-cols-4 xl:divide-x xl:divide-y-0">
        <Kpi
          label="样本总数"
          value={stats?.total ?? '-'}
          sub={`未平仓 ${stats?.open ?? '-'} / 已平仓 ${stats?.closed ?? '-'}${stats?.abandoned ? ` / 已放弃 ${stats.abandoned}` : ''}`}
        />
        <Kpi
          label="胜率"
          value={stats?.win_rate == null ? '-' : fmtPct(stats.win_rate, 1)}
          sub={`止盈 ${stats?.targeted ?? 0} / 止损 ${stats?.stopped ?? 0} / 超时 ${stats?.timeout ?? 0}`}
          tone={stats?.win_rate >= 50 ? 'up' : undefined}
        />
        <Kpi
          label="平均收益"
          value={stats?.avg_ret == null ? '-' : fmtPct(stats.avg_ret)}
          sub={`均盈 ${fmtPct(stats?.avg_win)} / 均亏 ${fmtPct(stats?.avg_loss)}`}
          tone={stats?.avg_ret == null ? undefined : stats.avg_ret >= 0 ? 'up' : 'down'}
        />
        <Kpi
          label={`${horizon} 均收益`}
          value={avgH == null ? '-' : fmtPct(avgH)}
          sub={`${nH} 个样本 / 保本命中 ${stats?.be_hit ?? 0}`}
          tone={avgH == null ? undefined : avgH >= 0 ? 'up' : 'down'}
          right={
            <div className="flex max-w-full items-center rounded-md border bg-input-bg p-0.5">
              {HORIZONS.map((h) => (
                <button
                  key={h}
                  type="button"
                  onClick={() => setHorizon(h)}
                  className={cn(
                    'rounded-sm px-1 py-0.5 text-[10px] transition-colors sm:px-1.5',
                    horizon === h ? 'bg-card font-medium text-foreground shadow-xs' : 'text-muted-foreground hover:text-foreground',
                  )}
                >
                  {h}
                </button>
              ))}
            </div>
          }
        />
      </div>

      <div className="dossier-sheet overflow-hidden">
        <div className="flex flex-wrap items-center gap-2 border-b bg-muted/35 px-4 py-2 text-[11px]">
          <span className="text-muted-foreground">各周期前向均值</span>
          {HORIZONS.map((h) => {
            const val = stats?.[`avg_${h}`]
            const cnt = stats?.[`n_${h}`] ?? 0
            return (
              <span key={h} className="tnum rounded-sm border bg-card px-2 py-0.5">
                {h} <b className={val == null ? '' : val >= 0 ? 'up' : 'down'}>{val == null ? '-' : fmtPct(val)}</b>
                <span className="text-muted-foreground"> ({cnt})</span>
              </span>
            )
          })}
          <span className="ml-auto text-muted-foreground">
            更新 {records.updated || stats?.updated || '-'} · 点击行看 K 线
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2 border-b px-4 py-2.5">
          <Tabs value={filter} onValueChange={setFilter} className="max-w-full">
            <TabsList className="max-w-full overflow-x-auto scroll-thin">
              <TabsTrigger value="all">全部 ({counts.all})</TabsTrigger>
              <TabsTrigger value="open">未平仓 ({counts.open})</TabsTrigger>
              <TabsTrigger value="targeted">止盈 ({counts.targeted})</TabsTrigger>
              <TabsTrigger value="stopped">止损 ({counts.stopped})</TabsTrigger>
              <TabsTrigger value="timeout">超时 ({counts.timeout})</TabsTrigger>
              {counts.abandoned > 0 && <TabsTrigger value="abandoned">已放弃 ({counts.abandoned})</TabsTrigger>}
            </TabsList>
          </Tabs>
          <div className="flex items-center rounded-md border bg-input-bg p-0.5 text-[11px]">
            {[
              { id: 'all', label: '两池' },
              { id: 'rec', label: '推荐池' },
              { id: 'watch', label: '观察池' },
            ].map((s) => (
              <button
                key={s.id}
                type="button"
                onClick={() => setSideFilter(s.id)}
                className={cn(
                  'rounded-sm px-2 py-1 transition-colors',
                  sideFilter === s.id ? 'bg-card font-medium text-foreground shadow-xs' : 'text-muted-foreground hover:text-foreground',
                )}
              >
                {s.label}
              </button>
            ))}
          </div>
          <div className="relative w-full sm:w-[150px]">
            <Search className="pointer-events-none absolute top-1/2 left-2 size-3 -translate-y-1/2 text-muted-foreground" />
            <Input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="代码或名称"
              className="h-8 pr-6 pl-7 text-[12px]"
            />
            {search && (
              <button
                type="button"
                aria-label="清除搜索"
                onClick={() => setSearch('')}
                className="absolute top-1/2 right-2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
              >
                <X className="size-3" />
              </button>
            )}
          </div>
          <span className="ml-auto text-[11px] text-muted-foreground">{rows.length} 条</span>
          <Button size="sm" disabled={running} onClick={fill}>
            <RefreshCw className="size-3.5" /> 回填前向收益
          </Button>
        </div>
        <DataTable
          columns={columns}
          rows={rows}
          rowKey="_key"
          onRowClick={(r) => setKlineRow(r)}
          selectedKey={klineRow?._key}
          maxHeight="calc(100dvh - 360px)"
          flush
          empty="还没有前向记录"
        />
      </div>

      <KlineDialog
        open={!!klineRow}
        onOpenChange={(o) => !o && setKlineRow(null)}
        code={klineRow ? String(klineRow.code) : ''}
        overridePlan={
          klineRow
            ? {
                price: klineRow.entry,
                buy_label: '入场',
                stop_loss: klineRow.stop,
                target_price: klineRow.target,
              }
            : null
        }
      />
    </div>
  )
}
