import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Activity, ChevronLeft, ChevronRight, History, Loader2, Play, Search, Send, ShoppingCart, X } from 'lucide-react'
import { toast } from 'sonner'
import { api, err, fmtNum, fmtPct, oddsLabel } from '@/api'
import { useApp, useRunning } from '@/store'
import { KLineChart } from '@/components/charts'
import { PoolTable } from '@/components/pool-table'
import { RiskLadder } from '@/components/risk-ladder'
import { useJobFinished } from '@/lib/hooks'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from '@/components/ui/empty'
import { Input } from '@/components/ui/input'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { cn } from '@/lib/utils'

const PERIODS = [60, 120, 250]

export default function StrategyPage() {
  const nav = useNavigate()
  const running = useRunning()
  const start = useApp((s) => s.start)
  const [last, setLast] = useState(null)
  const [hist, setHist] = useState({ days: [] })
  const [histDays, setHistDays] = useState(20)
  const [capital, setCapital] = useState(3000)
  const [push, setPush] = useState(true)
  const [selected, setSelected] = useState('')
  const [kline, setKline] = useState(null)
  const [days, setDays] = useState(120)
  const [loadingK, setLoadingK] = useState(false)
  const klineSeq = useRef(0)
  const [tab, setTab] = useState('rec')
  const [poolFilter, setPoolFilter] = useState('')
  const [histOpen, setHistOpen] = useState(false)

  const pool = useMemo(() => {
    const raw = (tab === 'rec' ? last?.rec : last?.watch) || []
    const q = poolFilter.trim().toLowerCase()
    if (!q) return raw
    return raw.filter((r) => String(r.code).toLowerCase().includes(q) || (r.name || '').toLowerCase().includes(q))
  }, [last, tab, poolFilter])

  const plan = useMemo(() => {
    const all = [...(last?.watch || []), ...(last?.rec || [])]
    const cur = selected ? all.find((s) => String(s.code) === selected) : null
    return cur || null
  }, [last, selected])

  const poolIdx = useMemo(() => pool.findIndex((r) => String(r.code) === selected), [pool, selected])

  const buyDetail = useMemo(() => {
    const d = plan?.buy_detail
    if (!d) return []
    if (Array.isArray(d)) return d.map((x) => [String(x), ''])
    return Object.entries(d).map(([k, v]) => [k, typeof v === 'object' ? JSON.stringify(v) : String(v)])
  }, [plan])

  const histStatsRows = useMemo(() => {
    const hs = plan?.hist_stats
    if (!hs || typeof hs !== 'object') return []
    return Object.entries(hs).filter(([, v]) => v && typeof v === 'object' && v.count > 0)
  }, [plan])

  const estShares = useMemo(() => {
    const p = Number(plan?.price)
    const c = Number(capital)
    if (!Number.isFinite(p) || p <= 0 || !Number.isFinite(c) || c <= 0) return null
    const lots = Math.floor(c / p / 100)
    const shares = lots * 100
    return { shares, cost: shares * p }
  }, [plan, capital])

  async function fetchKline(code, span = days) {
    if (!code) return
    const seq = ++klineSeq.current
    setLoadingK(true)
    try {
      const k = await api.get(`/api/kline?code=${encodeURIComponent(code)}&days=${span}`)
      if (seq === klineSeq.current) setKline(k)
    } catch (e) {
      if (seq === klineSeq.current) {
        setKline(null)
        toast.error(err(e))
      }
    } finally {
      if (seq === klineSeq.current) setLoadingK(false)
    }
  }

  function selectRow(row) {
    const code = String(row.code)
    setSelected(code)
    fetchKline(code, days)
  }

  function changeDays(nextDays) {
    setDays(nextDays)
    if (selected) fetchKline(selected, nextDays)
  }

  async function loadHistory(d = histDays) {
    try {
      setHist(await api.get(`/api/strategy/history?days=${d}`))
    } catch {
      setHist({ days: [] })
    }
  }

  async function load() {
    let data = null
    try {
      data = await api.get('/api/strategy/last-run')
    } catch {
      data = null
    }
    setLast(data)
    await loadHistory(histDays)
    if (!data) {
      setSelected('')
      setKline(null)
      return
    }
    const all = [...(data.rec || []), ...(data.watch || [])]
    const cur = selected ? all.find((s) => String(s.code) === selected) : null
    const first = cur || data.rec?.[0] || data.watch?.[0]
    if (first) selectRow(first)
    else {
      setSelected('')
      setKline(null)
    }
  }

  useEffect(() => {
    load()
    api
      .get('/api/settings')
      .then((s) => setCapital(s.capital))
      .catch(() => {})
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useJobFinished(['strategy2', 'push_last'], (job) => {
    if (job.state === 'done') {
      toast.success(job.job === 'push_last' ? '推送完成' : '策略2 完成')
      if (job.job === 'strategy2') load()
    } else if (job.state === 'error') {
      toast.error(`${job.label} 失败：${job.error || '见日志'}`)
    }
  })

  async function saveCapital() {
    const v = Number(capital)
    if (!Number.isFinite(v) || v < 100 || v > 100000000) {
      toast.error('资金范围 100 ~ 1 亿')
      return
    }
    try {
      const s = await api.put('/api/settings', { capital: v })
      setCapital(s.capital)
      toast.success(`资金已设为 ${s.capital}`)
    } catch (e) {
      toast.error(err(e))
    }
  }

  async function run() {
    try {
      await start('strategy2', { push }, '运行策略2')
    } catch (e) {
      toast.error(err(e))
    }
  }

  async function pushNow() {
    try {
      await start('push_last', {}, '手动推送')
    } catch (e) {
      toast.error(err(e))
    }
  }

  function goToBuy() {
    if (!plan) return
    nav('/holdings', {
      state: {
        buyPlan: {
          code: plan.code,
          name: plan.name,
          buy_price: plan.price,
          shares: estShares?.shares || 100,
          stop: plan.stop_loss,
          target: plan.target_price,
          odds: plan.odds,
          risk_level: plan.risk_level,
          level: plan.level,
        },
      },
    })
  }

  function goToWatch() {
    if (!plan) return
    nav('/watch', {
      state: {
        addWatch: {
          code: plan.code,
          name: plan.name,
          stop: plan.stop_loss,
          target: plan.target_price,
        },
      },
    })
  }

  const recLen = last?.rec?.length ?? 0
  const watchLen = last?.watch?.length ?? 0
  const sentiVal = Number(last?.senti ?? 0)
  const sentiText = !last ? '待运行' : sentiVal >= 65 ? '偏暖' : sentiVal >= 45 ? '中性偏稳' : '偏谨慎'

  return (
    <div className="space-y-4">
      <section className="dossier-masthead px-5 py-4" aria-label="今日策略研判">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
          <div className="min-w-0 flex-1 space-y-2">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11.5px] text-muted-foreground">
              <span className="font-medium text-primary">{last?.strategy || '策略2'} 均线回踩</span>
              <span className="h-3 w-px bg-border" />
              <span className="tnum">{last ? `更新于 ${last.time || '-'}` : '尚无运行记录'}</span>
              {estShares && plan && (
                <span className="tnum flex items-center gap-2 text-foreground">
                  <span className="hidden h-3 w-px bg-border sm:inline-block" />
                  <span>
                    聚焦 <b className="mono">{plan.code}</b>：按 ¥{capital} 可买 <b>{estShares.shares}</b> 股（约 ¥{estShares.cost.toFixed(0)}）
                  </span>
                </span>
              )}
            </div>
            <h1 className="font-editorial text-[20px] font-bold tracking-tight text-foreground sm:text-[22px]">
              {last
                ? `市场情绪 ${Math.round(sentiVal)}（${sentiText}），推荐池 ${recLen} 只、观察池 ${watchLen} 只`
                : '运行策略2 以生成今日均线反转候选池与买卖计划'}
            </h1>
            <p className="max-w-[68ch] text-[12px] text-muted-foreground">
              推荐池为今日满足回踩条件可直接按计划执行的标的，观察池为待确认标的。
            </p>
            <div className="flex flex-wrap items-center gap-2 pt-1">
              <span className="text-[12px] text-muted-foreground">参考资金</span>
              <Input
                type="number"
                min={100}
                max={100000000}
                step={500}
                value={capital ?? ''}
                onChange={(e) => setCapital(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') saveCapital()
                }}
                className="h-8 w-24 text-right tnum sm:w-[112px]"
              />
              <Button variant="outline" size="sm" onClick={saveCapital}>
                保存
              </Button>
              <div className="mx-1 hidden h-5 w-px bg-border sm:block" />
              <label className="flex cursor-pointer items-center gap-2 text-[12px] text-muted-foreground hover:text-foreground">
                <Checkbox checked={push} onCheckedChange={setPush} />
                完成后微信推送
              </label>
              <Button variant={plan ? 'outline' : 'default'} size="sm" disabled={running} onClick={run}>
                <Play className="size-3.5" /> 运行策略2
              </Button>
              <Button variant="ghost" size="sm" disabled={running || !last} onClick={pushNow}>
                <Send className="size-3.5" /> 推送到微信
              </Button>
            </div>
          </div>

          <div className="grid shrink-0 grid-cols-2 gap-4 border-t pt-3 sm:w-[300px] lg:grid-cols-1 lg:gap-3 lg:border-t-0 lg:border-l lg:pt-0 lg:pl-5">
            <ConvictionMeter label="市场情绪" value={last?.senti ?? 0} hint={sentiText} />
            <ConvictionMeter label="市场评分" value={last?.score ?? 0} hint={Number(last?.score ?? 0) >= 60 ? '强于基准' : '常规区间'} />
          </div>
        </div>
      </section>

      <div className="dossier-sheet grid items-start divide-y overflow-hidden xl:grid-cols-[minmax(440px,43%)_minmax(0,1fr)] xl:divide-x xl:divide-y-0">
        <div className="min-w-0 p-4">
          <div className="flex flex-wrap items-center gap-2 border-b pb-2.5">
            <Tabs value={tab} onValueChange={setTab}>
              <TabsList variant="line">
                <TabsTrigger value="rec">推荐池 ({recLen})</TabsTrigger>
                <TabsTrigger value="watch">观察池 ({watchLen})</TabsTrigger>
              </TabsList>
            </Tabs>
            <div className="relative w-full sm:ml-auto sm:w-[156px]">
              <Search className="pointer-events-none absolute top-1/2 left-2 size-3 -translate-y-1/2 text-muted-foreground" />
              <Input
                value={poolFilter}
                onChange={(e) => setPoolFilter(e.target.value)}
                placeholder="筛选代码或名称"
                className="h-7 pr-6 pl-6 text-[11px]"
              />
              {poolFilter && (
                <button
                  type="button"
                  aria-label="清除筛选"
                  onClick={() => setPoolFilter('')}
                  className="absolute top-1/2 right-1.5 -translate-y-1/2 text-muted-foreground hover:text-foreground"
                >
                  <X className="size-3" />
                </button>
              )}
            </div>
          </div>
          <div className="pt-2">
            {last ? (
              <PoolTable items={pool} kind={tab} selected={selected} height={410} flush onSelect={selectRow} />
            ) : (
              <Empty className="py-12">
                <EmptyHeader>
                  <EmptyTitle>还没有策略结果</EmptyTitle>
                  <EmptyDescription>点击上方「运行策略2」生成今日计划，或先同步本地行情数据</EmptyDescription>
                </EmptyHeader>
                <div className="mt-2 flex gap-2">
                  <Button size="sm" disabled={running} onClick={run}>
                    <Play className="size-3.5" /> 运行策略2
                  </Button>
                  <Button variant="outline" size="sm" onClick={() => nav('/data')}>
                    前往数据页同步
                  </Button>
                </div>
              </Empty>
            )}
          </div>
        </div>

        <div className="min-w-0 p-4 sm:p-5">
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <span className="font-editorial text-[16px] font-bold tracking-tight">{plan?.name || '个股研判'}</span>
            <span className="mono text-[12px] text-muted-foreground">{selected || '-'}</span>
            {plan?.risk_level && (
              <Badge variant="outline" className="border-transparent bg-muted text-[10px] text-muted-foreground">
                {plan.risk_level}
              </Badge>
            )}
            <div className="flex flex-wrap items-center gap-1.5 sm:ml-auto">
              <div className="flex items-center rounded-md border bg-input-bg p-0.5">
                {PERIODS.map((p) => (
                  <button
                    key={p}
                    type="button"
                    onClick={() => changeDays(p)}
                    className={cn(
                      'rounded-sm px-2 py-0.5 text-[11px] transition-colors',
                      days === p ? 'bg-card font-medium text-foreground shadow-xs' : 'text-muted-foreground hover:text-foreground',
                    )}
                  >
                    {p}日
                  </button>
                ))}
              </div>
              {pool.length > 1 && (
                <div className="flex items-center gap-0.5">
                  <Button
                    variant="outline"
                    size="icon-xs"
                    aria-label="上一只"
                    disabled={poolIdx <= 0}
                    onClick={() => poolIdx > 0 && selectRow(pool[poolIdx - 1])}
                  >
                    <ChevronLeft />
                  </Button>
                  <Button
                    variant="outline"
                    size="icon-xs"
                    aria-label="下一只"
                    disabled={poolIdx < 0 || poolIdx >= pool.length - 1}
                    onClick={() => poolIdx < pool.length - 1 && selectRow(pool[poolIdx + 1])}
                  >
                    <ChevronRight />
                  </Button>
                </div>
              )}
              {plan && (
                <>
                  <Button variant="default" size="xs" onClick={goToBuy}>
                    <ShoppingCart className="size-3" /> 去买入
                  </Button>
                  <Button variant="outline" size="xs" onClick={goToWatch}>
                    <Activity className="size-3" /> 去盯盘
                  </Button>
                </>
              )}
              <Button variant="ghost" size="xs" disabled={!last} onClick={() => setHistOpen(true)}>
                <History className="size-3.5" /> 历史信号
              </Button>
            </div>
          </div>
          {kline ? (
            <div className="relative">
              <KLineChart k={kline} height={310} viewDays={days} />
              {loadingK && (
                <div className="absolute inset-0 flex items-center justify-center rounded-md bg-card/55">
                  <Loader2 className="size-5 animate-spin text-muted-foreground" />
                </div>
              )}
            </div>
          ) : loadingK ? (
            <div className="flex h-[310px] items-center justify-center text-muted-foreground">
              <Loader2 className="size-5 animate-spin" />
            </div>
          ) : (
            <Empty className="py-16">
              <EmptyHeader>
                <EmptyTitle>选择左侧标的查看日线与买卖区间</EmptyTitle>
              </EmptyHeader>
            </Empty>
          )}

          {plan && (
            <>
              <div className="mt-4 border-t pt-3">
                <div className="mb-1.5 flex items-center justify-between text-[11px] text-muted-foreground">
                  <span>风控区间刻度</span>
                  <span className="tnum">
                    赔率 <b className="text-foreground">{fmtNum(plan.odds, 2)}</b>
                    {plan.odds_basis ? `（${oddsLabel(plan.odds_basis)}）` : ''}
                  </span>
                </div>
                <RiskLadder
                  stop={plan.stop_loss}
                  price={plan.price}
                  target={plan.target_price}
                  variant="detail"
                />
              </div>
              <div className="mt-3 grid grid-cols-2 border-y text-[12px] sm:grid-cols-4">
                <InfoCell label="买点" value={fmtNum(plan.price)} mono />
                <InfoCell label="止损" value={fmtNum(plan.stop_loss)} tone="down" mono />
                <InfoCell label="目标" value={fmtNum(plan.target_price)} tone="up" mono />
                <InfoCell
                  label="赔率"
                  value={
                    <span>
                      {fmtNum(plan.odds, 2)}
                      {plan.odds_basis && (
                        <span className="ml-1 text-[10px] font-normal text-muted-foreground">
                          {oddsLabel(plan.odds_basis)}
                        </span>
                      )}
                    </span>
                  }
                  mono
                />
                <InfoCell label="买分" value={fmtNum(plan.buy_score, 1)} mono />
                <InfoCell label="评分" value={fmtNum(plan.score, 1)} mono />
                <InfoCell label="等级" value={plan.level || '-'} />
                <InfoCell
                  label="计划仓位"
                  value={estShares ? `${estShares.shares} 股` : `${plan.satisfied ?? '-'}/${plan.cond_total ?? '-'}`}
                  mono
                />
              </div>
              {histStatsRows.length > 0 && (
                <div className="mt-3 flex flex-wrap items-center gap-2 text-[11px]">
                  <span className="font-medium text-muted-foreground">历史同信号回测</span>
                  {histStatsRows.map(([p, s]) => {
                    const wr = s.win_rate != null ? (Number(s.win_rate) <= 1 ? Number(s.win_rate) * 100 : Number(s.win_rate)) : null
                    const avg = s.avg_return != null ? Number(s.avg_return) * 100 : null
                    return (
                      <span key={p} className="tnum inline-flex items-center gap-1.5 rounded-md border bg-background px-2.5 py-1">
                        <span className="font-medium text-foreground">{/^\d+$/.test(String(p)) ? `${p}天` : p}</span>
                        <span className="text-muted-foreground">样本 {s.count}</span>
                        <span className="text-muted-foreground">胜率 {wr == null ? '-' : `${wr.toFixed(0)}%`}</span>
                        <span className={avg != null && avg >= 0 ? 'up font-medium' : 'down font-medium'}>{fmtPct(avg)}</span>
                      </span>
                    )
                  })}
                </div>
              )}
              {plan.extra_info && (
                <div className="mt-2.5 border-l-2 border-primary/50 pl-3 text-[12px] text-muted-foreground">
                  <span className="font-medium text-foreground">研判备注：</span>
                  {typeof plan.extra_info === 'string'
                    ? plan.extra_info
                    : Object.entries(plan.extra_info)
                        .map(([k, v]) => `${k}: ${v}`)
                        .join('；')}
                </div>
              )}
              {buyDetail.length > 0 && (
                <div className="mt-3 border-t pt-3">
                  <div className="mb-2 text-[11.5px] font-medium text-muted-foreground">买点分项得分</div>
                  <div className="grid gap-x-5 gap-y-2 sm:grid-cols-2">
                    {buyDetail.map(([k, v]) => {
                      const raw = v ? `${k}：${v}` : k
                      const m = String(raw).match(/^(.+?)\s*[:：]\s*([0-9]+(?:\.[0-9]+)?)\s*\/\s*([0-9]+(?:\.[0-9]+)?)$/)
                      if (m) {
                        const pct = Math.max(0, Math.min(100, (Number(m[2]) / Number(m[3])) * 100))
                        return (
                          <div key={k} className="space-y-1 text-[11.5px]">
                            <div className="flex items-center justify-between">
                              <span className="text-foreground">{m[1].trim()}</span>
                              <span className="tnum text-muted-foreground">
                                <b className="font-semibold text-foreground">{m[2]}</b> / {m[3]}
                              </span>
                            </div>
                            <div className="h-1.5 overflow-hidden rounded-xs bg-input-bg">
                              <div className="h-full bg-primary" style={{ width: `${pct.toFixed(0)}%` }} />
                            </div>
                          </div>
                        )
                      }
                      return (
                        <div key={k} className="text-[11.5px] text-muted-foreground">
                          {raw}
                        </div>
                      )
                    })}
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      </div>

      <Dialog open={histOpen} onOpenChange={setHistOpen}>
        <DialogContent className="sm:max-w-3xl">
          <DialogHeader>
            <div className="flex items-center justify-between pr-6">
              <div>
                <DialogTitle>历史信号（策略2）</DialogTitle>
                <DialogDescription>最近 {histDays} 个交易日的推荐池代码（点击代码跳转到该 K 线）</DialogDescription>
              </div>
              <div className="flex items-center rounded-lg border bg-muted/40 p-0.5">
                {[20, 60].map((d) => (
                  <button
                    key={d}
                    type="button"
                    onClick={() => {
                      setHistDays(d)
                      loadHistory(d)
                    }}
                    className={cn(
                      'rounded-md px-2 py-0.5 text-[11px] transition-colors',
                      histDays === d ? 'bg-card font-medium text-foreground shadow-xs' : 'text-muted-foreground hover:text-foreground',
                    )}
                  >
                    近 {d} 日
                  </button>
                ))}
              </div>
            </div>
          </DialogHeader>
          <div className="scroll-thin max-h-[480px] overflow-auto rounded-lg border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-[120px]">日期</TableHead>
                  <TableHead>信号</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {!(hist.days || []).length && (
                  <TableRow>
                    <TableCell colSpan={2} className="py-8 text-center text-muted-foreground">
                      暂无历史信号
                    </TableCell>
                  </TableRow>
                )}
                {(hist.days || []).map((row) => (
                  <TableRow key={row.date}>
                    <TableCell className="mono">{row.date}</TableCell>
                    <TableCell className="whitespace-normal">
                      <div className="flex flex-wrap gap-1">
                        {(row.codes || []).map((c) => (
                          <Badge
                            key={c}
                            variant="outline"
                            onClick={() => {
                              setSelected(String(c))
                              fetchKline(String(c), days)
                              setHistOpen(false)
                            }}
                            className="mono cursor-pointer font-normal transition-colors hover:border-primary hover:text-primary"
                          >
                            {c}
                          </Badge>
                        ))}
                        {!row.codes?.length && <span className="text-muted-foreground">—</span>}
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  )
}

function ConvictionMeter({ label, value = 0, hint }) {
  const n = Math.max(0, Math.min(100, Math.round(Number(value) || 0)))
  const barTone = n >= 65 ? 'bg-up' : n >= 45 ? 'bg-primary' : 'bg-down'
  return (
    <div className="space-y-1.5">
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-[11.5px] font-medium text-muted-foreground">{label}</span>
        <div className="flex items-baseline gap-1.5">
          {hint && <span className="text-[10.5px] text-muted-foreground">{hint}</span>}
          <span className="tnum text-[17px] font-semibold tracking-tight text-foreground">{n}</span>
        </div>
      </div>
      <div className="h-1.5 w-full overflow-hidden rounded-xs bg-input-bg">
        <div className={cn('h-full transition-[width] duration-300', barTone)} style={{ width: `${n}%` }} />
      </div>
    </div>
  )
}

function InfoCell({ label, value, tone, mono }) {
  return (
    <div className="border-r border-b px-2.5 py-2 last:border-r-0 [&:nth-child(4n)]:border-r-0 [&:nth-child(n+5)]:border-b-0">
      <div className="text-[10.5px] text-muted-foreground">{label}</div>
      <div className={`mt-0.5 text-[12.5px] font-semibold ${tone === 'up' ? 'up' : tone === 'down' ? 'down' : ''} ${mono ? 'mono' : ''}`}>
        {value}
      </div>
    </div>
  )
}
