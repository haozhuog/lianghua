import { useEffect, useMemo, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { Briefcase, LineChart, Loader2, Play, RefreshCw, Square, Target } from 'lucide-react'
import { toast } from 'sonner'
import { api, err, fmtNum, fmtPct, fmtTime } from '@/api'
import { useApp, useRunning } from '@/store'
import { IntradayChart } from '@/components/charts'
import { KlineDialog } from '@/components/kline-dialog'
import { RiskLadder } from '@/components/risk-ladder'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { cn } from '@/lib/utils'

function verdictType(v) {
  const s = String(v || '')
  if (s.includes('买') || s.includes('强')) return 'bad'
  if (s.includes('观望') || s.includes('震')) return 'warn'
  return 'info'
}

const VERDICT_TONE = {
  bad: 'pill-up border-transparent',
  warn: 'pill-warn border-transparent',
  info: 'pill-accent border-transparent',
}

export default function WatchPage() {
  const location = useLocation()
  const nav = useNavigate()
  const running = useRunning()
  const current = useApp((s) => s.current)
  const watchTick = useApp((s) => s.watchTick)
  const start = useApp((s) => s.start)
  const cancel = useApp((s) => s.cancel)

  const [codes, setCodes] = useState('')
  const [interval, setIntervalSec] = useState(60)
  const [pushAlert, setPushAlert] = useState(false)
  const [items, setItems] = useState([])
  const [loading, setLoading] = useState(false)
  const [lastTime, setLastTime] = useState(null)
  const [cachedFlag, setCachedFlag] = useState(false)
  const [plans, setPlans] = useState({})
  const [klineCode, setKlineCode] = useState('')
  const mounted = useRef(false)

  const codeList = useMemo(() => [...new Set(codes.split(/[\s,，;；]+/).filter(Boolean))], [codes])
  const levels = useMemo(() => {
    const lv = {}
    codeList.forEach((c) => {
      const p = plans[c]
      if (p) lv[c] = { stop: p.stop_loss ?? p.stop, target: p.target_price ?? p.target, name: p.name }
    })
    return lv
  }, [codeList, plans])
  const visibleItems = useMemo(
    () => items.filter((a) => codeList.includes(String(a.code))),
    [items, codeList],
  )
  const looping = running && current?.job === 'watch_loop'

  function mergeItems(list) {
    setItems((prev) => {
      const map = new Map(prev.filter((x) => !x.error).map((x) => [x.code, x]))
      ;(list || []).forEach((a) => map.set(a.code, { ...map.get(a.code), ...a }))
      return [...map.values()]
    })
  }

  async function loadPlans({ replaceCodes = false } = {}) {
    try {
      const d = await api.get('/api/strategy/last-run')
      const lv = {}
      ;[...(d.watch || []), ...(d.rec || [])].forEach((s) => {
        lv[String(s.code)] = s
      })
      setPlans((prev) => (replaceCodes ? { ...prev, ...lv } : { ...lv, ...prev }))
      const nextCodes = Object.keys(lv).join(', ')
      if (replaceCodes) {
        if (nextCodes) setCodes(nextCodes)
        else toast.info('策略两池暂无标的')
      } else {
        setCodes((cur) => cur || nextCodes)
      }
    } catch {
      if (replaceCodes) toast.info('尚未运行策略2')
    }
  }

  async function loadHoldingsPreset() {
    try {
      const h = await api.get('/api/holdings?check=true')
      const checks = h.checks || []
      if (!checks.length) {
        toast.info('当前无持仓')
        return
      }
      const lv = {}
      const nextCodes = []
      checks.forEach((c) => {
        const code = String(c.code)
        nextCodes.push(code)
        lv[code] = { stop_loss: c.eff_stop ?? c.stop, target_price: c.target, name: c.name, buyPrice: c.buy_price }
      })
      setPlans((prev) => ({ ...prev, ...lv }))
      setCodes(nextCodes.join(', '))
      toast.success(`已填入 ${nextCodes.length} 只持仓代码`)
    } catch (e) {
      toast.error(err(e))
    }
  }

  function syncFromStore() {
    const { watchData, watchUpdatedAt } = useApp.getState()
    const list = Object.values(watchData || {})
    if (list.length) {
      mergeItems(list.map((x) => ({ ...x.analysis, bars: x.bars })))
      setLastTime(watchUpdatedAt || Date.now() / 1000)
      setCachedFlag(false)
    }
  }

  useEffect(() => {
    const aw = location.state?.addWatch
    if (!aw?.code) return
    const code = String(aw.code)
    setPlans((prev) => ({
      ...prev,
      [code]: {
        stop_loss: aw.stop,
        target_price: aw.target,
        name: aw.name,
        buyPrice: aw.buyPrice,
      },
    }))
    setCodes((cur) => {
      const arr = cur.split(/[\s,，;；]+/).filter(Boolean)
      return arr.includes(code) ? cur : [...arr, code].join(', ')
    })
    nav(location.pathname, { replace: true, state: null })
  }, [location.state, location.pathname, nav])

  useEffect(() => {
    mounted.current = true
    ;(async () => {
      await loadPlans()
      syncFromStore()
    })()
    return () => {
      mounted.current = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    if (!mounted.current) return
    syncFromStore()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [watchTick])

  async function refreshOnce(force = true) {
    if (!codeList.length) {
      toast.warning('请先填写代码')
      return
    }
    setLoading(true)
    try {
      const r = await api.get(
        `/api/watch?codes=${encodeURIComponent(codeList.join(','))}&levels=${encodeURIComponent(JSON.stringify(levels))}&refresh=${force}`,
      )
      mergeItems(r.items)
      setLastTime(r.time)
      setCachedFlag(!!r.cached)
      const bad = (r.items || []).filter((x) => x.error)
      const staleItems = (r.items || []).filter((x) => x.stale)
      if (r.error) toast.warning(r.error)
      else if (bad.length) toast.warning(bad.map((x) => `${x.code}: ${x.error}`).join('；'))
      else if (staleItems.length) {
        toast.warning(staleItems.map((x) => `${x.code} 使用旧缓存(${x.stale_error || '刷新失败'})`).join('；'))
      }
    } catch (e) {
      toast.error(err(e))
    } finally {
      setLoading(false)
    }
  }

  async function startLoop() {
    if (!codeList.length) {
      toast.warning('请先填写代码')
      return
    }
    const sec = Number(interval)
    if (!Number.isFinite(sec) || sec < 10) {
      toast.warning('间隔至少 10 秒')
      return
    }
    try {
      setItems([])
      await start('watch_loop', { codes: codeList, levels, interval: sec, push: pushAlert }, '持续盯盘')
    } catch (e) {
      toast.error(err(e))
    }
  }

  return (
    <div className="space-y-4">
      <div className="dossier-sheet flex flex-wrap items-center gap-x-2 gap-y-2 px-4 py-3">
        <span className="text-[12px] text-muted-foreground">代码</span>
        <Input
          value={codes}
          onChange={(e) => setCodes(e.target.value)}
          placeholder="多个代码用逗号/空格分隔，默认取策略两池"
          className="mono h-8 w-full sm:w-[320px]"
        />
        <div className="flex items-center gap-1">
          <Button variant="outline" size="xs" onClick={() => loadPlans({ replaceCodes: true })} title="从上次策略2两池加载">
            <Target className="size-3" /> 策略两池
          </Button>
          <Button variant="outline" size="xs" onClick={loadHoldingsPreset} title="从当前持仓加载">
            <Briefcase className="size-3" /> 持仓
          </Button>
        </div>
        <span className="ml-1 text-[12px] text-muted-foreground">间隔</span>
        <Input
          type="number"
          min={10}
          step={10}
          value={interval}
          onChange={(e) => setIntervalSec(e.target.value)}
          className="h-8 w-[72px] text-right tnum"
        />
        <span className="text-[12px] text-muted-foreground">秒</span>
        <label className="ml-1 flex cursor-pointer items-center gap-2 text-[12px]">
          <Checkbox checked={pushAlert} onCheckedChange={setPushAlert} />
          微信告警
        </label>
        <Button size="sm" disabled={running || loading} onClick={() => refreshOnce(true)}>
          {loading ? <Loader2 className="size-3.5 animate-spin" /> : <RefreshCw className="size-3.5" />} 刷新一次
        </Button>
        <Button variant="outline" size="sm" className="text-up hover:text-up" disabled={running} onClick={startLoop}>
          <Play className="size-3.5" /> 持续盯盘
        </Button>
        {looping && (
          <Button variant="outline" size="sm" onClick={cancel}>
            <Square className="size-3.5" /> 停止
          </Button>
        )}
        <span className="text-[11px] text-muted-foreground sm:ml-auto">
          {lastTime ? `更新 ${fmtTime(lastTime)}${cachedFlag ? '（缓存）' : ''} · ` : ''}共 {codeList.length} 只
        </span>
      </div>

      {!visibleItems.length ? (
        <div className="dossier-sheet px-4 py-12 text-center text-[12px] text-muted-foreground">
          <div>尚无分时数据。点击「刷新一次」拉取 5 分钟分时并按盯盘规则打分，或「持续盯盘」由后台轮询。</div>
          {codeList.length > 0 && (
            <Button size="sm" variant="outline" className="mt-3" disabled={running || loading} onClick={() => refreshOnce(true)}>
              <RefreshCw className="size-3.5" /> 立即拉取 ({codeList.length} 只)
            </Button>
          )}
        </div>
      ) : (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,430px),1fr))] gap-4">
          {visibleItems.map((a) => {
            const vType = verdictType(a.verdict)
            const p = plans[String(a.code)]
            return (
              <div
                key={a.code}
                className={cn(
                  'dossier-sheet flex flex-col gap-2 p-4 transition-colors',
                  vType === 'bad' && 'border-t-2 border-t-up',
                )}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <span className="font-editorial text-[14px] font-bold">{a.name || p?.name || ''}</span>
                    <span className="mono ml-1.5 text-[12px] text-muted-foreground">{a.code}</span>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <Button
                      variant="ghost"
                      size="icon-xs"
                      title="查看日线 K 线"
                      aria-label={`查看 ${a.code} 日线`}
                      onClick={() => setKlineCode(String(a.code))}
                    >
                      <LineChart className="size-3.5" />
                    </Button>
                    <Badge variant="outline" className={VERDICT_TONE[vType]}>
                      {a.verdict || a.error || '-'}
                    </Badge>
                  </div>
                </div>

                {a.error ? (
                  <div className="py-6 text-center text-[12px] text-muted-foreground">{a.error}</div>
                ) : (
                  <>
                    <div className="mono flex flex-wrap items-baseline gap-x-3.5 gap-y-1 text-[12px]">
                      <span>
                        现价 <b className="text-[14px]">{fmtNum(a.price)}</b>
                      </span>
                      <span className={a.chg_pct >= 0 ? 'up' : 'down'}>{fmtPct(a.chg_pct)}</span>
                      <span className="text-muted-foreground">评分 {a.score ?? '-'}</span>
                      <span className="text-muted-foreground">{[a.orb_state, a.mom_tag].filter(Boolean).join(' / ')}</span>
                      <span className="ml-auto text-[11px] text-muted-foreground">{a.time || ''}</span>
                    </div>
                    <div className="mono flex flex-wrap gap-x-3.5 gap-y-1 text-[11px] text-muted-foreground">
                      <span>
                        止损 <span className="down">{fmtNum(a.stop)}</span>（{fmtPct(a.to_stop)}）
                      </span>
                      <span>
                        目标 <span className="up">{fmtNum(a.target)}</span>（{fmtPct(a.to_target)}）
                      </span>
                      <span>VWP偏离 {fmtPct(a.vwap_dev)}</span>
                      <span>量比 {a.vol_ratio ?? '-'}</span>
                    </div>
                    {a.stop != null && a.target != null && (
                      <RiskLadder stop={a.stop} price={a.price} target={a.target} variant="compact" className="py-0.5" />
                    )}
                    {(a.mom_tip || a.decline) && (
                      <div className="text-[11.5px] text-muted-foreground">
                        {a.mom_tip} {a.decline}
                      </div>
                    )}
                    <IntradayChart
                      bars={a.bars || []}
                      stop={a.stop}
                      target={a.target}
                      prevClose={a.prev_close}
                      buyPrice={p?.buyPrice}
                      height={180}
                    />
                  </>
                )}
              </div>
            )
          })}
        </div>
      )}

      <KlineDialog
        open={!!klineCode}
        onOpenChange={(o) => !o && setKlineCode('')}
        code={klineCode}
        overridePlan={
          klineCode && levels[klineCode]
            ? {
                stop_loss: levels[klineCode].stop,
                target_price: levels[klineCode].target,
              }
            : null
        }
      />
    </div>
  )
}
