import { useEffect, useMemo, useState } from 'react'
import { Download, FileText, Folder, RefreshCw, Search, X } from 'lucide-react'
import { toast } from 'sonner'
import { api, err, fmtSize, fmtTime } from '@/api'
import { useApp, useRunning } from '@/store'
import { useJobFinished } from '@/lib/hooks'
import { useConfirm } from '@/components/confirm'
import { KlineDialog } from '@/components/kline-dialog'
import { DataTable } from '@/components/data-table'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { cn } from '@/lib/utils'

const JOBS = ['fetch_data', 'clear_cache', 'clear_data']

function AdjBadge({ value }) {
  if (!value) return <span className="rounded bg-muted px-1.5 text-[10px] text-muted-foreground">无</span>
  const good = value === 'hfq'
  return (
    <span className={good ? 'pill-down rounded px-1.5 text-[10px] font-medium' : 'pill-warn rounded px-1.5 text-[10px] font-medium'}>
      {value}
    </span>
  )
}

export default function DataPage() {
  const [status, setStatus] = useState(null)
  const [loading, setLoading] = useState(false)
  const [search, setSearch] = useState('')
  const [adjFilter, setAdjFilter] = useState('all')
  const [cache, setCache] = useState(null)
  const [cacheOpen, setCacheOpen] = useState(false)
  const [tree, setTree] = useState(null)
  const [treeOpen, setTreeOpen] = useState(false)
  const [klineCode, setKlineCode] = useState('')
  const [klineOpen, setKlineOpen] = useState(false)
  const running = useRunning()
  const start = useApp((s) => s.start)
  const attach = useApp((s) => s.attach)
  const { confirm } = useConfirm()

  const load = async () => {
    setLoading(true)
    try {
      setStatus(await api.get('/api/data/status'))
    } catch (e) {
      toast.error(err(e))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load()
  }, [])

  useJobFinished(JOBS, async (cur) => {
    if (cur.state === 'done') toast.success(`${cur.label} 完成`)
    else if (cur.state === 'error') toast.error(`${cur.label} 失败：${cur.error || '见日志'}`)
    await load()
  })

  const adjStats = useMemo(() => {
    const all = status?.items || []
    let hfq = 0
    let other = 0
    for (const i of all) {
      if (i.adjusted === 'hfq') hfq++
      else other++
    }
    return { total: all.length, hfq, other }
  }, [status])

  const items = useMemo(() => {
    const s = search.trim().toLowerCase()
    const all = status?.items || []
    return all.filter((i) => {
      if (adjFilter === 'hfq' && i.adjusted !== 'hfq') return false
      if (adjFilter === 'other' && i.adjusted === 'hfq') return false
      if (s && !i.code.toLowerCase().includes(s) && !(i.name || '').toLowerCase().includes(s)) return false
      return true
    })
  }, [status, search, adjFilter])

  const openKline = (row) => {
    setKlineCode(String(row.code))
    setKlineOpen(true)
  }

  const run = async (job, label) => {
    try {
      await start(job, {}, label)
    } catch (e) {
      toast.error(err(e))
    }
  }

  const clearCache = async () => {
    const ok = await confirm({
      title: '清空缓存',
      description: '清空 data/cache 下的复权缓存？（保留前向记录、盯盘状态、历史信号）',
      confirmText: '清空',
      destructive: true,
    })
    if (ok) await run('clear_cache', '清空缓存')
  }

  const clearData = async () => {
    const ok = await confirm({
      title: '清空数据',
      description: `将删除 data/ETF 下全部 ${status?.count ?? ''} 只 CSV，之后需要重新抓取。确定？`,
      confirmText: '确定清空',
      destructive: true,
    })
    if (!ok) return
    const again = await confirm({
      title: '再次确认',
      description: '此操作不可恢复，建议先在「备份」页创建快照。',
      confirmText: '我已知晓，继续清空',
      destructive: true,
    })
    if (!again) return
    try {
      const t = await api.post('/api/data/clear-data', { confirm: true })
      attach(t.id)
    } catch (e) {
      toast.error(err(e))
    }
  }

  const showCache = async () => {
    try {
      setCache(await api.get('/api/data/cache'))
      setCacheOpen(true)
    } catch (e) {
      toast.error(err(e))
    }
  }

  const showTree = async () => {
    try {
      setTree(await api.get('/api/data/tree'))
      setTreeOpen(true)
    } catch (e) {
      toast.error(err(e))
    }
  }

  const columns = [
    { key: 'code', label: '代码', width: 80, className: 'mono', sortable: true },
    { key: 'name', label: '名称', width: 140, className: 'max-w-[160px] truncate', title: (r) => r.name },
    { key: 'rows', label: '行数', width: 80, align: 'right', sortable: true },
    { key: 'first', label: '起始', width: 105, sortable: true, className: 'mono' },
    { key: 'last', label: '最新', width: 105, sortable: true, className: 'mono' },
    { key: 'adjusted', label: '复权', width: 70, render: (r) => <AdjBadge value={r.adjusted} /> },
    { key: 'size', label: '大小', width: 80, align: 'right', render: (r) => fmtSize(r.size) },
    { key: 'mtime', label: '更新时间', width: 162, render: (r) => fmtTime(r.mtime) },
  ]

  const dirRows = (rows) => (
    <DataTable
      columns={[
        {
          key: 'name',
          label: '名称',
          render: (r) => (
            <span className="inline-flex items-center gap-1.5">
              {r.is_dir ? <Folder className="size-3.5 text-warn" /> : <FileText className="size-3.5 text-muted-foreground" />}
              {r.name}
            </span>
          ),
        },
        { key: 'files', label: '文件数', width: 90, align: 'right' },
        { key: 'size', label: '大小', width: 100, align: 'right', render: (r) => fmtSize(r.size) },
        { key: 'mtime', label: '修改时间', width: 160, render: (r) => fmtTime(r.mtime) },
      ]}
      rows={rows}
      rowKey="name"
      maxHeight={420}
      empty="空目录"
    />
  )

  return (
    <div className="space-y-4">
      <div className="ledger-strip grid grid-cols-2 divide-y divide-border lg:grid-cols-4 lg:divide-x lg:divide-y-0">
        <div className="ledger-cell">
          <div className="kpi-label">ETF 数量</div>
          <div className="kpi-value">{status?.count ?? '-'}</div>
          <div className="kpi-sub">{status?.total_rows ?? '-'} 行 K 线</div>
        </div>
        <div className="ledger-cell">
          <div className="kpi-label">最新日期</div>
          <div className="kpi-value text-[17px]">{status?.latest_date ?? '-'}</div>
          <div className="kpi-sub">最早 {status?.oldest_date ?? '-'}</div>
        </div>
        <div className="ledger-cell">
          <div className="kpi-label">数据目录</div>
          <div className="kpi-value truncate text-[13px]" title={status?.etf_dir}>
            {status?.etf_dir ?? '-'}
          </div>
          <div className="kpi-sub">{fmtSize(status?.sizes?.etf || (status ? status.total_rows * 70 : null))}</div>
        </div>
        <div className="ledger-cell">
          <div className="kpi-label">缓存</div>
          <div className="kpi-value">{fmtSize(status?.cache_size)}</div>
          <div className="kpi-sub">qfq 复权缓存等</div>
        </div>
      </div>

      <div className="dossier-sheet overflow-hidden">
        <div className="flex flex-wrap items-center gap-2 border-b px-4 py-3">
          <div className="relative w-full sm:w-[220px]">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" />
            <Input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="搜索代码或名称"
              className="pr-7 pl-8"
            />
            {search && (
              <button
                type="button"
                aria-label="清除搜索"
                onClick={() => setSearch('')}
                className="absolute top-1/2 right-2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
              >
                <X className="size-3.5" />
              </button>
            )}
          </div>
          <div className="flex items-center rounded-md border bg-input-bg p-0.5 text-[11px]">
            {[
              { id: 'all', label: `全部 (${adjStats.total})` },
              { id: 'hfq', label: `hfq (${adjStats.hfq})` },
              ...(adjStats.other > 0 ? [{ id: 'other', label: `未复权/异常 (${adjStats.other})` }] : []),
            ].map((f) => (
              <button
                key={f.id}
                type="button"
                onClick={() => setAdjFilter(f.id)}
                className={cn(
                  'rounded-sm px-2.5 py-1 transition-colors',
                  adjFilter === f.id ? 'bg-card font-medium text-foreground shadow-xs' : 'text-muted-foreground hover:text-foreground',
                )}
              >
                {f.label}
              </button>
            ))}
          </div>
          <Button size="sm" disabled={running} onClick={() => run('fetch_data', '抓取数据')}>
            <Download /> 抓取数据
          </Button>
          <Button size="sm" variant="outline" onClick={load} disabled={loading}>
            <RefreshCw className={loading ? 'animate-spin' : ''} /> 刷新状态
          </Button>
          <Button size="sm" variant="outline" onClick={showCache}>
            查看缓存
          </Button>
          <Button size="sm" variant="outline" onClick={showTree}>
            查看结构
          </Button>
          <Button size="sm" variant="outline" className="text-warn hover:text-warn" disabled={running} onClick={clearCache}>
            清空缓存
          </Button>
          <Button size="sm" variant="destructive" disabled={running} onClick={clearData}>
            清空数据
          </Button>
          <span className="flex-1" />
          <span className="text-[11px] text-muted-foreground">点击任意行看 K 线</span>
        </div>

        <DataTable
          columns={columns}
          rows={items}
          rowKey="code"
          selectedKey={klineOpen ? klineCode : null}
          onRowClick={openKline}
          maxHeight="calc(100dvh - 300px)"
          flush
          empty={loading ? '加载中…' : search || adjFilter !== 'all' ? '没有匹配的 ETF' : '暂无数据，点击「抓取数据」'}
          footer={`${items.length} 只 · 数据目录 ${status?.etf_dir || '-'}`}
        />
      </div>

      <KlineDialog open={klineOpen} onOpenChange={setKlineOpen} code={klineCode} onCodeChange={setKlineCode} items={items} />

      <Dialog open={cacheOpen} onOpenChange={setCacheOpen}>
        <DialogContent className="max-w-[92vw] sm:max-w-[70vw]">
          <DialogHeader>
            <DialogTitle className="text-[14px]">缓存目录</DialogTitle>
            <DialogDescription className="font-mono text-[11px]">
              {cache?.dir} · 共 {fmtSize(cache?.size)}
            </DialogDescription>
          </DialogHeader>
          {dirRows(cache?.entries || [])}
        </DialogContent>
      </Dialog>

      <Dialog open={treeOpen} onOpenChange={setTreeOpen}>
        <DialogContent className="max-w-[92vw] sm:max-w-[78vw]">
          <DialogHeader>
            <DialogTitle className="text-[14px]">目录结构</DialogTitle>
          </DialogHeader>
          <Tabs defaultValue="data">
            <TabsList variant="line">
              {['data', 'archive', 'config'].map((sec) => (
                <TabsTrigger key={sec} value={sec}>
                  {sec}
                </TabsTrigger>
              ))}
            </TabsList>
            {['data', 'archive', 'config'].map((sec) => (
              <TabsContent key={sec} value={sec} className="mt-2">
                <div className="mb-2 font-mono text-[11px] text-muted-foreground">{tree?.[sec]?.dir}</div>
                {dirRows(tree?.[sec]?.children || [])}
              </TabsContent>
            ))}
          </Tabs>
        </DialogContent>
      </Dialog>
    </div>
  )
}
