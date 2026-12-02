import { useEffect, useMemo, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { Activity, LineChart, Loader2, RefreshCw, X } from 'lucide-react'
import { toast } from 'sonner'
import { api, err, fmtNum, fmtPct, today } from '@/api'
import { useApp, useRunning } from '@/store'
import { DataTable } from '@/components/data-table'
import { KlineDialog } from '@/components/kline-dialog'
import { RiskLadder } from '@/components/risk-ladder'
import { useJobFinished } from '@/lib/hooks'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'

const EMPTY_BUY = { code: '', name: '', price: '', shares: '', day: today(), note: '', stop: '', target: '', plan: null }
const EMPTY_SELL = { code: '', price: '', day: today(), note: '' }

function levelType(lv) {
  if (lv === null || lv === undefined || lv === '') return 'muted'
  const n = Number(lv)
  if (Number.isFinite(n)) {
    if (n >= 3) return 'bad'
    if (n >= 1) return 'warn'
    return 'good'
  }
  const s = String(lv)
  if (s.includes('离场') || s.includes('止损') || s === 'C') return 'bad'
  if (s.includes('注意') || s.includes('警示') || s === 'B') return 'warn'
  return 'good'
}

function formatLedgerCell(val) {
  if (val == null || val === '') return '-'
  if (typeof val === 'object') {
    if (Array.isArray(val)) return val.join(', ')
    const keys = Object.keys(val)
    if (!keys.length) return '-'
    const parts = []
    for (const k of ['stop', 'target', 'be_trigger', 'be_price']) {
      if (val[k] != null) parts.push(`${k}:${val[k]}`)
    }
    return parts.length ? parts.join(' / ') : JSON.stringify(val)
  }
  return String(val)
}

function pnlTone(v) {
  if (v == null) return 'text-muted-foreground'
  return v >= 0 ? 'up' : 'down'
}

const TONE = {
  bad: 'pill-up border-transparent',
  warn: 'pill-warn border-transparent',
  good: 'pill-down border-transparent',
  muted: 'border-transparent bg-muted text-muted-foreground',
}

export default function HoldingsPage() {
  const location = useLocation()
  const nav = useNavigate()
  const running = useRunning()
  const start = useApp((s) => s.start)
  const [data, setData] = useState({ holdings: {}, closed: {}, checks: [] })
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [submitting, setSubmitting] = useState('')
  const [buyForm, setBuyForm] = useState(() => ({ ...EMPTY_BUY, day: today() }))
  const [sellForm, setSellForm] = useState(() => ({ ...EMPTY_SELL, day: today() }))
  const [klineRow, setKlineRow] = useState(null)
  const loadedOnce = useRef(false)
  const sellCodeRef = useRef(null)

  useEffect(() => {
    const bp = location.state?.buyPlan
    if (!bp?.code) return
    setBuyForm({
      code: String(bp.code),
      name: bp.name || '',
      price: bp.buy_price != null ? String(bp.buy_price) : '',
      shares: bp.shares ? String(bp.shares) : '100',
      day: today(),
      note: bp.level ? `策略2 ${bp.level}` : '',
      stop: bp.stop != null ? String(bp.stop) : '',
      target: bp.target != null ? String(bp.target) : '',
      plan: {
        stop: bp.stop,
        target: bp.target,
        odds: bp.odds,
        risk_level: bp.risk_level,
        level: bp.level,
      },
    })
    nav(location.pathname, { replace: true, state: null })
  }, [location.state, location.pathname, nav])

  const checks = data.checks || []

  const summary = useMemo(() => {
    let cost = 0
    let mkt = 0
    let pnl = 0
    let warnCount = 0
    let exitCount = 0
    let beCount = 0
    let errorCount = 0
    for (const c of checks) {
      if (c.error) {
        errorCount++
        continue
      }
      const sh = Number(c.shares) || 0
      const bp = Number(c.buy_price) || 0
      const pr = Number(c.price) || bp
      cost += bp * sh
      mkt += pr * sh
      const amt = c.pnl_amount != null ? Number(c.pnl_amount) : NaN
      pnl += Number.isFinite(amt) ? amt : (pr - bp) * sh
      const lt = levelType(c.level)
      if (lt === 'bad') exitCount++
      else if (lt === 'warn') warnCount++
      if (c.be_hit) beCount++
    }
    const pnlPct = cost > 0 ? (pnl / cost) * 100 : null
    return {
      count: checks.length - errorCount, cost, mkt, pnl, pnlPct,
      exitCount, warnCount, beCount, errorCount,
    }
  }, [checks])

  const holdingRows = useMemo(
    () => Object.entries(data.holdings || {}).map(([code, h]) => ({ code, ...h })),
    [data.holdings],
  )
  const holdingKeys = useMemo(() => {
    const s = new Set()
    holdingRows.forEach((r) => Object.keys(r).forEach((k) => k !== 'code' && s.add(k)))
    return [...s]
  }, [holdingRows])

  const holdingCols = useMemo(
    () => [
      { key: 'code', label: '代码', width: 80, className: 'mono' },
      ...holdingKeys.map((k) => ({
        key: k,
        label: k,
        render: (r) => <span className="block max-w-[200px] truncate">{formatLedgerCell(r[k])}</span>,
        title: (r) => formatLedgerCell(r[k]),
      })),
    ],
    [holdingKeys],
  )

  const closedRows = useMemo(() => {
    const raw = data.closed || {}
    const list = Array.isArray(raw) ? raw : Object.entries(raw).map(([k, v]) => ({ _id: k, ...(typeof v === 'object' ? v : { val: v }) }))
    return list.map((r, i) => ({ ...r, _key: r._id || `${r.code || 'c'}-${i}` })).reverse()
  }, [data.closed])

  const closedCols = [
    { key: 'code', label: '代码', width: 76, className: 'mono', render: (r) => r.code || r._id || '-' },
    { key: 'name', label: '名称', width: 100, className: 'max-w-[110px] truncate', title: (r) => r.name },
    { key: 'buy_date', label: '买入日', width: 92, className: 'mono' },
    { key: 'sell_date', label: '卖出日', width: 92, className: 'mono' },
    { key: 'buy_price', label: '买价', width: 70, align: 'right', className: 'mono', render: (r) => fmtNum(r.buy_price) },
    { key: 'sell_price', label: '卖价', width: 70, align: 'right', className: 'mono', render: (r) => fmtNum(r.sell_price) },
    {
      key: 'pnl_pct',
      label: '收益率',
      width: 78,
      align: 'right',
      sortable: true,
      render: (r) => <span className={`mono ${pnlTone(r.pnl_pct)}`}>{fmtPct(r.pnl_pct)}</span>,
    },
    { key: 'note', label: '备注', render: (r) => <span className="text-[11px] text-muted-foreground">{r.note || '-'}</span> },
  ]

  async function load(check = true) {
    if (loadedOnce.current) setRefreshing(true)
    else setLoading(true)
    try {
      setData(await api.get(`/api/holdings?check=${check}`))
    } catch (e) {
      toast.error(err(e))
    } finally {
      loadedOnce.current = true
      setLoading(false)
      setRefreshing(false)
    }
  }

  useEffect(() => {
    load(true)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useJobFinished(['holdings_check'], async (job) => {
    if (job.state === 'done') toast.success('持仓检查完成')
    else if (job.state === 'error') toast.error(job.error || '见日志')
    await load(true)
  })

  async function doBuy(e) {
    e.preventDefault()
    const code = buyForm.code.trim()
    const price = Number(buyForm.price)
    const shares = Number(buyForm.shares)
    if (!code) return toast.error('请填写代码')
    if (!Number.isFinite(price) || price <= 0) return toast.error('价格需大于 0')
    if (!Number.isInteger(shares) || shares < 100) return toast.error('份额需为不小于 100 的整数')
    if (submitting) return
    const stopRaw = String(buyForm.stop ?? '').trim()
    const targetRaw = String(buyForm.target ?? '').trim()
    const stopNum = stopRaw !== '' ? Number(stopRaw) : null
    const targetNum = targetRaw !== '' ? Number(targetRaw) : null
    if (stopNum !== null && (!Number.isFinite(stopNum) || stopNum <= 0)) return toast.error('止损价需大于 0')
    if (targetNum !== null && (!Number.isFinite(targetNum) || targetNum <= 0)) return toast.error('目标价需大于 0')
    const nextPlan = buyForm.plan ? { ...buyForm.plan } : {}
    if (stopNum != null) nextPlan.stop = stopNum
    else delete nextPlan.stop
    if (targetNum != null) nextPlan.target = targetNum
    else delete nextPlan.target
    for (const k of Object.keys(nextPlan)) {
      if (nextPlan[k] === undefined || nextPlan[k] === null) delete nextPlan[k]
    }
    const plan = Object.keys(nextPlan).length ? nextPlan : undefined
    setSubmitting('buy')
    try {
      const r = await api.post('/api/holdings/buy', {
        code,
        name: buyForm.name,
        price,
        shares,
        day: buyForm.day,
        note: buyForm.note,
        ...(plan ? { plan } : {}),
      })
      toast.success(r.msg)
      setBuyForm({ ...EMPTY_BUY, day: today() })
      await load(true)
    } catch (ex) {
      toast.error(err(ex))
    } finally {
      setSubmitting('')
    }
  }

  async function doSell(e) {
    e.preventDefault()
    const code = sellForm.code.trim()
    if (!code) return toast.error('请填写代码')
    const body = { code, day: sellForm.day, note: sellForm.note }
    if (sellForm.price !== null && sellForm.price !== '') {
      const price = Number(sellForm.price)
      if (!Number.isFinite(price) || price <= 0) return toast.error('价格需大于 0，留空则按收盘价')
      body.price = price
    }
    if (submitting) return
    setSubmitting('sell')
    try {
      const r = await api.post('/api/holdings/sell', body)
      toast.success(r.msg)
      setSellForm({ ...EMPTY_SELL, day: today() })
      await load(true)
    } catch (ex) {
      toast.error(err(ex))
    } finally {
      setSubmitting('')
    }
  }

  async function runCheck() {
    try {
      await start('holdings_check', {}, '持仓检查')
    } catch (e) {
      toast.error(err(e))
    }
  }

  function fillSell(row) {
    setSellForm((f) => ({
      ...f,
      code: row.code,
      price: row.price != null ? String(row.price) : '',
      day: today(),
    }))
    sellCodeRef.current?.focus()
  }

  const estBuyCost = useMemo(() => {
    const p = Number(buyForm.price)
    const s = Number(buyForm.shares)
    return Number.isFinite(p) && p > 0 && Number.isFinite(s) && s > 0 ? p * s : null
  }, [buyForm.price, buyForm.shares])

  const selectedHolding = useMemo(
    () => checks.find((c) => String(c.code) === sellForm.code.trim()),
    [checks, sellForm.code],
  )

  const checkCols = [
    { key: 'code', label: '代码', width: 74, className: 'mono', sortable: true },
    { key: 'name', label: '名称', width: 108, render: (r) => <span className="block max-w-[120px] truncate">{r.name || '-'}</span>, title: (r) => r.name },
    { key: 'price', label: '现价', width: 74, align: 'right', render: (r) => <span className="mono">{fmtNum(r.price)}</span> },
    {
      key: 'buy_price',
      label: '成本 / 建仓',
      width: 92,
      align: 'right',
      render: (r) => (
        <div className="mono leading-tight">
          {fmtNum(r.buy_price)}
          <div className="text-[10px] text-muted-foreground">{r.buy_date}</div>
        </div>
      ),
    },
    { key: 'shares', label: '份额', width: 70, align: 'right', className: 'mono' },
    {
      key: 'hold_days',
      label: '持有',
      width: 72,
      align: 'right',
      sortable: true,
      render: (r) => (
        <div className="mono leading-tight">
          <span>{r.hold_days ?? '-'}天</span>
          {r.time_left != null && <div className="text-[10px] text-muted-foreground">余{r.time_left}天</div>}
        </div>
      ),
    },
    {
      key: 'pnl_pct',
      label: '盈亏',
      width: 94,
      align: 'right',
      sortable: true,
      render: (r) => (
        <div className="leading-tight">
          <span className={`mono ${pnlTone(r.pnl_pct)}`}>{fmtPct(r.pnl_pct)}</span>
          <div className="mono text-[10px] text-muted-foreground">{fmtNum(r.pnl_amount, 0)}</div>
        </div>
      ),
    },
    {
      key: 'stop',
      label: '风控区间',
      width: 158,
      render: (r) => (
        <RiskLadder
          stop={r.stop}
          effStop={r.eff_stop}
          beTrigger={r.be_trigger}
          price={r.price}
          target={r.target}
          variant="compact"
        />
      ),
    },
    {
      key: 'verdict',
      label: '离场判定',
      width: 130,
      render: (r) => (
        <div className="flex flex-wrap items-center gap-1">
          <Badge variant="outline" className={r.error ? TONE.bad : TONE[levelType(r.level)]}>
            {r.verdict || (r.error ? '数据异常' : '-')}
          </Badge>
          {r.be_hit && (
            <Badge variant="outline" className="pill-accent px-1.5 text-[10px]" title={`保本线 ${fmtNum(r.be_price)}`}>
              保本
            </Badge>
          )}
          {r.abandon_warn && (
            <Badge variant="outline" className="pill-warn px-1.5 text-[10px]" title="低开/跌破弃仓预警">
              弃仓警
            </Badge>
          )}
          {r.fee_warn && (
            <Badge variant="outline" className="border-transparent bg-muted px-1.5 text-[10px] text-muted-foreground" title="小仓位手续费提示">
              费率
            </Badge>
          )}
        </div>
      ),
    },
    {
      key: 'signals',
      label: '信号',
      render: (r) => (
        <span
          className="block max-w-[220px] truncate text-[11px] text-muted-foreground"
          title={(r.signals || []).map((s) => (Array.isArray(s) ? s[0] : s)).join(' / ')}
        >
          {(r.signals || []).map((s) => (Array.isArray(s) ? s[0] : s)).join(' / ') || '-'}
        </span>
      ),
    },
    {
      key: 'op',
      label: '操作',
      width: 108,
      render: (r) => (
        <div className="flex items-center gap-1" onClick={(e) => e.stopPropagation()}>
          <Button variant="ghost" size="icon-xs" title="查看 K 线" aria-label={`查看 ${r.code} K 线`} onClick={() => setKlineRow(r)}>
            <LineChart className="size-3.5" />
          </Button>
          <Button
            variant="ghost"
            size="icon-xs"
            title="转入盯盘"
            aria-label={`盯盘 ${r.code}`}
            onClick={() => nav('/watch', { state: { addWatch: { code: r.code, name: r.name, stop: r.eff_stop ?? r.stop, target: r.target, buyPrice: r.buy_price } } })}
          >
            <Activity className="size-3.5" />
          </Button>
          <Button variant="link" size="xs" className="h-auto px-1" onClick={() => fillSell(r)}>
            卖出
          </Button>
        </div>
      ),
    },
  ]

  return (
    <div className="space-y-4">
      <div className="ledger-strip grid grid-cols-2 divide-y divide-border lg:grid-cols-4 lg:divide-x lg:divide-y-0">
        <div className="ledger-cell">
          <div className="kpi-label">当前持仓</div>
          <div className="kpi-value">{summary.count} 只</div>
          <div className="kpi-sub">
            离场 {summary.exitCount} / 警示 {summary.warnCount} / 保本 {summary.beCount}
            {summary.errorCount > 0 ? ` / 异常 ${summary.errorCount}` : ''}
          </div>
        </div>
        <div className="ledger-cell">
          <div className="kpi-label">总市值 / 成本</div>
          <div className="kpi-value">¥{summary.mkt.toFixed(0)}</div>
          <div className="kpi-sub">成本 ¥{summary.cost.toFixed(0)}</div>
        </div>
        <div className="ledger-cell">
          <div className="kpi-label">浮动盈亏</div>
          <div className={`kpi-value ${summary.count === 0 ? '' : summary.pnl > 0 ? 'up' : summary.pnl < 0 ? 'down' : ''}`}>
            {summary.count === 0 ? '-' : `${summary.pnl > 0 ? '+' : ''}¥${summary.pnl.toFixed(0)}`}
          </div>
          <div className="kpi-sub">收益率 {summary.pnlPct == null ? '-' : fmtPct(summary.pnlPct)}</div>
        </div>
        <div className="ledger-cell">
          <div className="kpi-label">已平仓归档</div>
          <div className="kpi-value">{closedRows.length} 笔</div>
          <div className="kpi-sub">台账 data/holdings/holdings.json</div>
        </div>
      </div>

      <div className="dossier-sheet overflow-hidden">
        <div className="flex flex-wrap items-center gap-2 border-b px-4 py-3">
          <div className="section-title">
            持仓判定 <span className="extra">{checks.length} 只</span>
          </div>
          <span className="hidden text-[12px] text-muted-foreground md:inline">点击行查看日线与止损目标，点「卖出」自动填表</span>
          <div className="flex flex-wrap gap-2 sm:ml-auto">
            <Button variant="outline" size="sm" onClick={() => load(true)} disabled={loading || refreshing}>
              <RefreshCw className={`size-3.5 ${loading || refreshing ? 'animate-spin' : ''}`} /> 刷新
            </Button>
            <Button size="sm" disabled={running} onClick={runCheck}>
              <RefreshCw className="size-3.5" /> 持仓检查
            </Button>
          </div>
        </div>
        {loading ? (
          <div className="space-y-1.5 p-4">
            {Array.from({ length: 4 }).map((_, i) => (
              <Skeleton key={i} className="h-7 w-full" />
            ))}
          </div>
        ) : (
          <div className="relative">
            <DataTable
              columns={checkCols}
              rows={checks}
              rowKey="code"
              onRowClick={(r) => setKlineRow(r)}
              maxHeight={360}
              flush
              empty="当前无持仓"
            />
            {refreshing && (
              <div className="absolute inset-0 flex items-center justify-center bg-card/55">
                <Loader2 className="size-5 animate-spin text-muted-foreground" />
              </div>
            )}
          </div>
        )}
      </div>

      <div className="grid items-start gap-4 xl:grid-cols-3">
        <form onSubmit={doBuy} className="dossier-sheet min-w-0 p-4">
          <div className="mb-3 flex items-center justify-between">
            <div className="section-title">登记买入</div>
            {buyForm.plan && (
              <Badge variant="outline" className="pill-accent gap-1 text-[10px]">
                已带入策略计划
                <button
                  type="button"
                  aria-label="清除策略计划"
                  onClick={() => setBuyForm((f) => ({ ...f, plan: null, stop: '', target: '' }))}
                >
                  <X className="size-3" />
                </button>
              </Badge>
            )}
          </div>
          <div className="space-y-2">
            <FormRow label="代码">
              <Input value={buyForm.code} onChange={(e) => setBuyForm({ ...buyForm, code: e.target.value })} placeholder="如 512670" className="h-8 w-full min-w-0 mono" />
            </FormRow>
            <FormRow label="名称">
              <Input value={buyForm.name} onChange={(e) => setBuyForm({ ...buyForm, name: e.target.value })} placeholder="可空，自动按文件名" className="h-8 w-full min-w-0" />
            </FormRow>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <FormRow label="价格">
                <Input type="number" step="0.001" value={buyForm.price} onChange={(e) => setBuyForm({ ...buyForm, price: e.target.value })} className="h-8 w-full min-w-0 mono" placeholder="0.000" />
              </FormRow>
              <FormRow label="份额">
                <Input type="number" step="1" value={buyForm.shares} onChange={(e) => setBuyForm({ ...buyForm, shares: e.target.value })} className="h-8 w-full min-w-0 mono" placeholder="100" />
              </FormRow>
            </div>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <FormRow label="止损">
                <Input type="number" step="0.001" value={buyForm.stop} onChange={(e) => setBuyForm({ ...buyForm, stop: e.target.value })} className="h-8 w-full min-w-0 mono" placeholder="可选" />
              </FormRow>
              <FormRow label="目标">
                <Input type="number" step="0.001" value={buyForm.target} onChange={(e) => setBuyForm({ ...buyForm, target: e.target.value })} className="h-8 w-full min-w-0 mono" placeholder="可选" />
              </FormRow>
            </div>
            <FormRow label="日期">
              <Input type="date" value={buyForm.day} onChange={(e) => setBuyForm({ ...buyForm, day: e.target.value })} className="h-8 w-full min-w-0 mono" />
            </FormRow>
            <FormRow label="备注">
              <Input value={buyForm.note} onChange={(e) => setBuyForm({ ...buyForm, note: e.target.value })} className="h-8 w-full min-w-0" />
            </FormRow>
          </div>
          {estBuyCost != null && (
            <div className="tnum mt-2 text-right text-[11px] text-muted-foreground">
              预计金额 <b className="text-foreground">¥{estBuyCost.toFixed(2)}</b>
            </div>
          )}
          <Button type="submit" variant="outline" size="sm" className="mt-3 w-full" disabled={submitting === 'buy'}>
            {submitting === 'buy' && <Loader2 className="size-3.5 animate-spin" />} 登记买入
          </Button>
        </form>

        <form onSubmit={doSell} className="dossier-sheet min-w-0 p-4">
          <div className="mb-3 flex items-center justify-between">
            <div className="section-title">登记卖出</div>
            {checks.length > 0 && (
              <div className="flex flex-wrap gap-1">
                {checks.slice(0, 4).map((c) => (
                  <button
                    key={c.code}
                    type="button"
                    onClick={() => fillSell(c)}
                    className="mono rounded border bg-muted/40 px-1.5 py-0.5 text-[10px] text-muted-foreground hover:border-primary hover:text-primary"
                  >
                    {c.code}
                  </button>
                ))}
              </div>
            )}
          </div>
          <div className="space-y-2">
            <FormRow label="代码">
              <Input ref={sellCodeRef} value={sellForm.code} onChange={(e) => setSellForm({ ...sellForm, code: e.target.value })} placeholder="如 512670" className="h-8 w-full min-w-0 mono" />
            </FormRow>
            <FormRow label="价格">
              <Input type="number" step="0.001" value={sellForm.price} onChange={(e) => setSellForm({ ...sellForm, price: e.target.value })} className="h-8 w-full min-w-0 mono" placeholder="留空按当日收盘" />
            </FormRow>
            <FormRow label="日期">
              <Input type="date" value={sellForm.day} onChange={(e) => setSellForm({ ...sellForm, day: e.target.value })} className="h-8 w-full min-w-0 mono" />
            </FormRow>
            <FormRow label="备注">
              <Input value={sellForm.note} onChange={(e) => setSellForm({ ...sellForm, note: e.target.value })} className="h-8 w-full min-w-0" />
            </FormRow>
          </div>
          {selectedHolding && (
            <div className="tnum mt-2 rounded-md border bg-muted/40 px-2.5 py-1.5 text-[11px] text-muted-foreground">
              当前持仓：{selectedHolding.name} · {selectedHolding.shares} 股 · 成本 {fmtNum(selectedHolding.buy_price)} · 现价 {fmtNum(selectedHolding.price)}
            </div>
          )}
          <Button type="submit" variant="destructive" size="sm" className="mt-3 w-full" disabled={submitting === 'sell'}>
            {submitting === 'sell' && <Loader2 className="size-3.5 animate-spin" />} 登记卖出
          </Button>
        </form>

        <div className="dossier-sheet min-w-0 p-4">
          <Tabs defaultValue="closed">
            <div className="mb-2 flex items-center justify-between">
              <TabsList variant="line">
                <TabsTrigger value="closed">已平仓 ({closedRows.length})</TabsTrigger>
                <TabsTrigger value="ledger">原始台账 ({holdingRows.length})</TabsTrigger>
              </TabsList>
            </div>
            <TabsContent value="closed">
              <DataTable columns={closedCols} rows={closedRows} rowKey="_key" maxHeight={265} empty="暂无已平仓记录" />
            </TabsContent>
            <TabsContent value="ledger">
              <DataTable columns={holdingCols} rows={holdingRows} rowKey="code" maxHeight={265} empty="空" />
            </TabsContent>
          </Tabs>
        </div>
      </div>

      <KlineDialog
        open={!!klineRow}
        onOpenChange={(o) => !o && setKlineRow(null)}
        code={klineRow ? String(klineRow.code) : ''}
        items={checks}
        onCodeChange={(nextCode) => setKlineRow(checks.find((c) => String(c.code) === nextCode) || null)}
        overridePlan={
          klineRow
            ? {
                price: klineRow.buy_price,
                buy_label: '买入',
                stop_loss: klineRow.stop,
                eff_stop: klineRow.eff_stop,
                be_trigger: klineRow.be_trigger,
                target_price: klineRow.target,
              }
            : null
        }
      />
    </div>
  )
}

function FormRow({ label, children }) {
  return (
    <div className="grid grid-cols-[44px_minmax(0,1fr)] items-center gap-2">
      <Label className="text-[12px] font-normal text-muted-foreground">{label}</Label>
      {children}
    </div>
  )
}
