import { useMemo, useState } from 'react'
import { ArrowDown, ArrowUp, ChevronsUpDown } from 'lucide-react'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { cn } from '@/lib/utils'

// 轻量数据表：粘性表头、本地排序、行选中、固定高度滚动。
// columns: { key, label, width?, align?, className?, sortable?, sortValue?, render?(row), title? }
export function DataTable({
  columns,
  rows = [],
  rowKey = 'code',
  onRowClick,
  selectedKey,
  initialSort,
  rowClassName,
  maxHeight,
  empty = '暂无数据',
  footer,
  flush = false,
  className,
  headerClassName,
}) {
  const [sort, setSort] = useState(() => initialSort || { key: null, dir: 'asc' })

  const sorted = useMemo(() => {
    if (!sort.key) return rows
    const col = columns.find((c) => c.key === sort.key)
    const pick = (row) => (col?.sortValue ? col.sortValue(row) : row[sort.key])
    return [...rows].sort((a, b) => {
      const va = pick(a)
      const vb = pick(b)
      if (va == null && vb == null) return 0
      if (va == null) return 1
      if (vb == null) return -1
      let cmp
      if (typeof va === 'number' && typeof vb === 'number') cmp = va - vb
      else cmp = String(va).localeCompare(String(vb), 'zh-CN', { numeric: true })
      return sort.dir === 'asc' ? cmp : -cmp
    })
  }, [rows, sort, columns])

  const toggle = (col) => {
    if (!col.sortable) return
    setSort((s) =>
      s.key === col.key ? { key: col.key, dir: s.dir === 'asc' ? 'desc' : 'asc' } : { key: col.key, dir: 'asc' },
    )
  }

  return (
    <div
      className={cn(
        flush ? 'overflow-hidden bg-card' : 'overflow-hidden rounded-lg border bg-card shadow-[var(--card-shadow)]',
        className,
      )}
    >
      <div className="scroll-thin overflow-auto" style={maxHeight ? { maxHeight } : undefined}>
        <Table>
          <TableHeader className={cn('sticky top-0 z-10 bg-muted/95 backdrop-blur-xs', headerClassName)}>
            <TableRow className="hover:bg-transparent">
              {columns.map((c) => (
                <TableHead
                  key={c.key}
                  style={c.width ? { width: c.width, minWidth: c.width } : undefined}
                  className={cn(c.align === 'right' && 'text-right', c.sortable && 'cursor-pointer select-none hover:text-foreground')}
                  onClick={() => toggle(c)}
                >
                  <span className={cn('inline-flex items-center gap-1', c.align === 'right' && 'flex-row-reverse')}>
                    {c.label}
                    {c.sortable &&
                      (sort.key === c.key ? (
                        sort.dir === 'asc' ? <ArrowUp className="size-3" /> : <ArrowDown className="size-3" />
                      ) : (
                        <ChevronsUpDown className="size-3 opacity-30" />
                      ))}
                  </span>
                </TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {sorted.map((row, i) => {
              const key = typeof rowKey === 'function' ? rowKey(row) : row[rowKey] ?? i
              const selected = selectedKey != null && String(selectedKey) === String(key)
              return (
                <TableRow
                  key={key}
                  data-state={selected ? 'selected' : undefined}
                  className={cn(
                    onRowClick && 'cursor-pointer',
                    selected && 'bg-accent-tint/70 shadow-[inset_3px_0_0_var(--primary)]',
                    rowClassName?.(row, selected),
                  )}
                  onClick={onRowClick ? () => onRowClick(row) : undefined}
                >
                  {columns.map((c) => (
                    <TableCell
                      key={c.key}
                      className={cn('py-2 md:py-1.5', c.align === 'right' && 'text-right tnum', c.className)}
                      title={c.title ? c.title(row) : undefined}
                    >
                      {c.render ? c.render(row) : (row[c.key] ?? '-')}
                    </TableCell>
                  ))}
                </TableRow>
              )
            })}
          </TableBody>
        </Table>
        {!rows.length && <div className="px-3 py-10 text-center text-[12px] text-muted-foreground">{empty}</div>}
      </div>
      {footer && <div className="border-t bg-muted/20 px-3 py-1.5 text-[11px] text-muted-foreground">{footer}</div>}
    </div>
  )
}
