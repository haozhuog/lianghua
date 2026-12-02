import { DataTable } from '@/components/data-table'
import { RiskLadder } from '@/components/risk-ladder'
import { fmtNum, oddsLabel } from '@/api'
import { cn } from '@/lib/utils'

function levelTone(lv) {
  if (!lv) return 'bg-muted text-muted-foreground'
  const s = String(lv)
  if (s.includes('A') || s.includes('高')) return 'pill-down'
  if (s.includes('C') || s.includes('低')) return 'pill-up'
  return 'pill-warn'
}

export function PoolTable({ items = [], kind = 'rec', selected = '', height = 340, flush = false, onSelect }) {
  const columns = [
    {
      key: 'code',
      label: '标的',
      width: 96,
      sortable: true,
      render: (r) => (
        <div className="min-w-0 leading-tight">
          <div className="mono font-semibold text-foreground">{r.code}</div>
          <div className="max-w-[90px] truncate text-[11px] text-muted-foreground" title={r.name}>
            {r.name || '-'}
          </div>
        </div>
      ),
    },
    {
      key: 'buy_score',
      label: '买分',
      width: 52,
      align: 'right',
      className: 'tnum font-medium',
      sortable: true,
      render: (r) => (r.buy_score == null ? '-' : r.buy_score),
    },
    {
      key: 'price',
      label: '现价',
      width: 60,
      align: 'right',
      className: 'mono font-medium',
      sortable: true,
      render: (r) => fmtNum(r.price),
    },
    {
      key: 'risk_ladder',
      label: '风控区间',
      width: 136,
      render: (r) => (
        <RiskLadder
          stop={r.stop_loss}
          effStop={r.eff_stop}
          beTrigger={r.be_trigger}
          price={r.price}
          target={r.target_price}
          variant="compact"
        />
      ),
    },
    {
      key: 'odds',
      label: '赔率',
      width: 54,
      align: 'right',
      className: 'tnum',
      sortable: true,
      render: (r) => (
        <span title={oddsLabel(r.odds_basis)}>{r.odds == null ? '-' : Number(r.odds).toFixed(2)}</span>
      ),
    },
    ...(kind === 'rec'
      ? [
          {
            key: 'score',
            label: '评分',
            width: 52,
            align: 'right',
            className: 'tnum',
            sortable: true,
            render: (r) => (r.score == null ? '-' : Math.round(r.score)),
          },
          {
            key: 'level',
            label: '等级',
            width: 60,
            render: (r) =>
              r.level ? (
                <span className={cn('inline-flex rounded-md px-1.5 py-0.5 text-[10px] font-semibold leading-none', levelTone(r.level))}>
                  {r.level}
                </span>
              ) : (
                '-'
              ),
          },
        ]
      : []),
  ]
  return (
    <DataTable
      columns={columns}
      rows={items}
      selectedKey={selected}
      rowKey="code"
      maxHeight={height}
      flush={flush}
      onRowClick={(r) => onSelect?.(r)}
      empty="暂无标的"
    />
  )
}
