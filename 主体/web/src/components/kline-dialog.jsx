import { useEffect, useMemo, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, Loader2 } from 'lucide-react'
import { toast } from 'sonner'
import { api, err, fmtNum, oddsLabel } from '@/api'
import { KLineChart } from '@/components/charts'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { cn } from '@/lib/utils'

const PERIODS = [60, 120, 250, 500]

export function KlineDialog({ open, onOpenChange, code, onCodeChange, items = [], overridePlan = null }) {
  const [days, setDays] = useState(120)
  const [kline, setKline] = useState(null)
  const [loading, setLoading] = useState(false)
  const [narrow, setNarrow] = useState(() => (typeof window !== 'undefined' ? window.innerWidth < 640 : false))
  const seqRef = useRef(0)
  const prevCodeRef = useRef('')

  useEffect(() => {
    const onResize = () => setNarrow(window.innerWidth < 640)
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])

  const chartHeight = narrow ? 300 : 480

  const idx = useMemo(() => {
    if (!code || !items.length) return -1
    return items.findIndex((x) => String(x.code) === String(code))
  }, [code, items])

  useEffect(() => {
    if (!open) {
      seqRef.current += 1
      prevCodeRef.current = ''
      setKline(null)
      setLoading(false)
      return
    }
    if (!code) {
      seqRef.current += 1
      prevCodeRef.current = ''
      setKline(null)
      setLoading(false)
      return
    }
    if (prevCodeRef.current !== code) {
      prevCodeRef.current = code
      setKline(null)
    }
    const seq = ++seqRef.current
    setLoading(true)
    api
      .get(`/api/kline?code=${encodeURIComponent(code)}&days=${days}`)
      .then((res) => {
        if (seq === seqRef.current) setKline(res)
      })
      .catch((e) => {
        if (seq === seqRef.current) {
          setKline(null)
          toast.error(err(e))
        }
      })
      .finally(() => {
        if (seq === seqRef.current) setLoading(false)
      })
  }, [open, code, days])

  useEffect(() => {
    if (!open || !onCodeChange || items.length <= 1) return undefined
    const onKey = (e) => {
      if (e.key === 'ArrowLeft' && idx > 0) onCodeChange(String(items[idx - 1].code))
      if (e.key === 'ArrowRight' && idx >= 0 && idx < items.length - 1) onCodeChange(String(items[idx + 1].code))
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, onCodeChange, items, idx])

  const mergedKline = useMemo(() => {
    if (!kline) return null
    if (!overridePlan) return kline
    return { ...kline, plan: { ...(kline.plan || {}), ...overridePlan } }
  }, [kline, overridePlan])

  const plan = mergedKline?.plan
  const lastClose = mergedKline?.close?.length ? mergedKline.close[mergedKline.close.length - 1] : null
  const prevClose = mergedKline?.close?.length >= 2 ? mergedKline.close[mergedKline.close.length - 2] : null
  const chgPct = lastClose != null && prevClose ? ((lastClose - prevClose) / prevClose) * 100 : null

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[96vw] p-3 sm:max-w-[84vw] sm:p-5">
        <DialogHeader>
          <div className="flex flex-wrap items-center gap-2 pr-6">
            <DialogTitle className="text-[14px]">
              {mergedKline?.name || items[idx]?.name || ''}{' '}
              <span className="font-mono text-muted-foreground">{code || ''}</span>
            </DialogTitle>
            {lastClose != null && (
              <span className="tnum flex items-baseline gap-1.5 text-[13px] font-semibold">
                <span>{fmtNum(lastClose)}</span>
                {chgPct != null && (
                  <span className={chgPct >= 0 ? 'up text-[11px]' : 'down text-[11px]'}>
                    {chgPct >= 0 ? '+' : ''}
                    {chgPct.toFixed(2)}%
                  </span>
                )}
              </span>
            )}
            <div className="flex flex-wrap items-center gap-1.5 sm:ml-auto">
              <div className="flex items-center rounded-lg border bg-muted/40 p-0.5">
                {PERIODS.map((p) => (
                  <button
                    key={p}
                    type="button"
                    onClick={() => setDays(p)}
                    className={cn(
                      'rounded-md px-2 py-0.5 text-[11px] transition-colors',
                      days === p ? 'bg-card font-medium text-foreground shadow-xs' : 'text-muted-foreground hover:text-foreground',
                    )}
                  >
                    {p}日
                  </button>
                ))}
              </div>
              {onCodeChange && items.length > 1 && (
                <div className="flex items-center gap-1">
                  <Button
                    variant="outline"
                    size="icon-xs"
                    aria-label="上一只"
                    title="上一只 (←)"
                    disabled={idx <= 0}
                    onClick={() => idx > 0 && onCodeChange(String(items[idx - 1].code))}
                  >
                    <ChevronLeft />
                  </Button>
                  <span className="tnum min-w-[44px] text-center text-[11px] text-muted-foreground">
                    {idx >= 0 ? `${idx + 1}/${items.length}` : '-'}
                  </span>
                  <Button
                    variant="outline"
                    size="icon-xs"
                    aria-label="下一只"
                    title="下一只 (→)"
                    disabled={idx < 0 || idx >= items.length - 1}
                    onClick={() => idx < items.length - 1 && onCodeChange(String(items[idx + 1].code))}
                  >
                    <ChevronRight />
                  </Button>
                </div>
              )}
            </div>
          </div>
          <DialogDescription className="text-[11px]">
            日线 · 前复权 · 最近 {days} 个交易日{items.length > 1 ? '（支持键盘 ← / → 切换标的）' : ''}
          </DialogDescription>
        </DialogHeader>

        <div className="relative">
          {mergedKline ? (
            <KLineChart k={mergedKline} height={chartHeight} viewDays={days} />
          ) : (
            <div className="flex items-center justify-center text-muted-foreground" style={{ height: chartHeight }}>
              {loading ? <Loader2 className="size-5 animate-spin" /> : '暂无 K 线数据'}
            </div>
          )}
          {loading && mergedKline && (
            <div className="absolute inset-0 flex items-center justify-center rounded-lg bg-card/55">
              <Loader2 className="size-5 animate-spin text-muted-foreground" />
            </div>
          )}
        </div>

        {plan && (
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-lg border bg-muted/35 px-3 py-1.5 text-[11px] text-muted-foreground">
            {plan.price != null && (
              <span>
                {plan.buy_label || '买点'} <b className="mono text-foreground">{fmtNum(plan.price)}</b>
              </span>
            )}
            {plan.stop_loss != null && (
              <span>
                止损 <b className="mono down">{fmtNum(plan.stop_loss)}</b>
              </span>
            )}
            {plan.eff_stop != null && plan.eff_stop !== plan.stop_loss && (
              <span>
                有效止损 <b className="mono text-warn">{fmtNum(plan.eff_stop)}</b>
              </span>
            )}
            {plan.target_price != null && (
              <span>
                目标 <b className="mono up">{fmtNum(plan.target_price)}</b>
              </span>
            )}
            {plan.odds != null && (
              <span>
                赔率 <b className="mono text-foreground">{Number(plan.odds).toFixed(2)}</b>
                {plan.odds_basis && <span>（{oddsLabel(plan.odds_basis)}）</span>}
              </span>
            )}
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}
