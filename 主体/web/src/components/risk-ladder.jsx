import { fmtNum } from '@/api'
import { cn } from '@/lib/utils'

/**
 * 三点风险标尺（Morning Note 签名组件）：
 * 将「止损 → 保本/有效止损 → 现价 → 目标」压缩成单条实色比例刻度，
 * 避免散落的价位数字失去空间位置感。
 */
export function RiskLadder({
  stop,
  effStop,
  beTrigger,
  price,
  target,
  variant = 'compact',
  className,
}) {
  const toNum = (v) => {
    if (v == null || (typeof v === 'string' && v.trim() === '')) return null
    const n = Number(v)
    return Number.isFinite(n) && n > 0 ? n : null
  }
  const s = toNum(stop)
  const t = toNum(target)
  const p = toNum(price)
  const hasRange = s !== null && t !== null && t > s
  const hasPrice = p !== null

  if (!hasRange) {
    return (
      <div className={cn('mono text-[11px] text-muted-foreground', className)}>
        {s !== null ? <span className="down">{fmtNum(s)}</span> : '-'}
        <span className="mx-1">/</span>
        {t !== null ? <span className="up">{fmtNum(t)}</span> : '-'}
      </div>
    )
  }

  const span = t - s
  const clamp = (pct) => Math.max(2, Math.min(98, pct))
  const pricePct = hasPrice ? clamp(((p - s) / span) * 100) : 50

  const es = toNum(effStop)
  const effPct = es !== null && es !== s && es > s && es < t ? clamp(((es - s) / span) * 100) : null

  const be = toNum(beTrigger)
  const bePct = be !== null && be > s && be < t ? clamp(((be - s) / span) * 100) : null

  const distStop = hasPrice && p > 0 ? ((p - (es ?? s)) / p) * 100 : null
  const distTarget = hasPrice && p > 0 ? ((t - p) / p) * 100 : null

  const nearStop = hasPrice && p <= (es ?? s) * 1.01
  const nearTarget = hasPrice && p >= t * 0.99

  return (
    <div
      className={cn(
        'flex flex-col',
        variant === 'compact' ? 'min-w-[120px] gap-1' : 'w-full gap-1.5',
        className,
      )}
      title={
        hasPrice
          ? `止损 ${fmtNum(s)}${effPct !== null ? ` · 有效 ${fmtNum(es)}` : ''} · 现价 ${fmtNum(p)} · 目标 ${fmtNum(t)}`
          : `止损 ${fmtNum(s)} · 目标 ${fmtNum(t)}`
      }
    >
      <div
        className={cn(
          'relative w-full overflow-visible rounded-xs border bg-input-bg',
          variant === 'compact' ? 'h-1.5' : 'h-2',
        )}
      >
        <div
          className={cn(
            'absolute inset-y-0 left-0 rounded-xs transition-[width] duration-200',
            nearStop ? 'bg-down' : nearTarget ? 'bg-up' : 'bg-primary',
          )}
          style={{ width: `${pricePct.toFixed(1)}%` }}
        />
        {effPct !== null && (
          <div
            className="absolute top-[-2px] h-2.5 w-[2px] -translate-x-1/2 bg-warn"
            style={{ left: `${effPct.toFixed(1)}%` }}
            title={`有效止损 ${fmtNum(es)}`}
          />
        )}
        {bePct !== null && effPct === null && (
          <div
            className="absolute top-[-2px] h-2.5 w-[2px] -translate-x-1/2 bg-warn"
            style={{ left: `${bePct.toFixed(1)}%` }}
            title={`保本触发 ${fmtNum(be)}`}
          />
        )}
        {hasPrice && (
          <div
            className={cn(
              'absolute top-1/2 -translate-x-1/2 -translate-y-1/2 rounded-xs bg-foreground ring-1 ring-card',
              variant === 'compact' ? 'h-3 w-1' : 'h-3.5 w-1.5',
            )}
            style={{ left: `${pricePct.toFixed(1)}%` }}
          />
        )}
      </div>

      <div className="mono flex items-center justify-between gap-2 text-[10px] leading-none">
        <span className="down">
          {variant === 'detail' && <span className="mr-1 text-muted-foreground">止损</span>}
          {fmtNum(es ?? s)}
          {variant === 'detail' && distStop != null && (
            <span className="ml-1 text-muted-foreground">(-{Math.max(0, distStop).toFixed(1)}%)</span>
          )}
        </span>
        {variant === 'detail' && hasPrice && (
          <span className="font-semibold text-foreground">现 {fmtNum(p)}</span>
        )}
        <span className="up">
          {variant === 'detail' && <span className="mr-1 text-muted-foreground">目标</span>}
          {fmtNum(t)}
          {variant === 'detail' && distTarget != null && (
            <span className="ml-1 text-muted-foreground">(+{Math.max(0, distTarget).toFixed(1)}%)</span>
          )}
        </span>
      </div>
    </div>
  )
}
