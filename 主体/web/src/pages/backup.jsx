import { useEffect, useMemo, useState } from 'react'
import { FolderPlus, RefreshCw } from 'lucide-react'
import { toast } from 'sonner'
import { api, err, fmtSize } from '@/api'
import { useApp, useRunning } from '@/store'
import { useConfirm } from '@/components/confirm'
import { useJobFinished } from '@/lib/hooks'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { RadioGroup, RadioGroupItem } from '@/components/ui/radio-group'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Textarea } from '@/components/ui/textarea'

const SNAP_PRESETS = ['调仓前', '参数调整前', '升级代码前', '日常归档']
const COMMIT_PRESETS = ['日常快照更新', '策略与UI优化', '持仓台账记录']

export default function BackupPage() {
  const running = useRunning()
  const start = useApp((s) => s.start)
  const { confirm, prompt } = useConfirm()

  const [tab, setTab] = useState('snap')
  const [snaps, setSnaps] = useState([])
  const [dir, setDir] = useState('')
  const [keepLatest, setKeepLatest] = useState(5)
  const [git, setGit] = useState(null)
  const [commitMsg, setCommitMsg] = useState('')
  const [view, setView] = useState(null)
  const [viewOpen, setViewOpen] = useState(false)
  const [restoreTarget, setRestoreTarget] = useState(null)
  const [restoreCodeOnly, setRestoreCodeOnly] = useState('code')
  const [restoreOpen, setRestoreOpen] = useState(false)

  const totalSnapSize = useMemo(() => snaps.reduce((acc, s) => acc + (Number(s.size) || 0), 0), [snaps])

  async function load() {
    try {
      const r = await api.get('/api/backup')
      setSnaps(r.snapshots || [])
      setDir(r.dir)
      setKeepLatest(r.keep_latest)
    } catch (e) {
      toast.error(err(e))
    }
  }

  async function loadGit() {
    try {
      setGit(await api.get('/api/git/status'))
    } catch (e) {
      toast.error(err(e))
    }
  }

  useEffect(() => {
    load()
  }, [])

  useEffect(() => {
    if (tab === 'git') loadGit()
  }, [tab])

  useJobFinished(['backup_create', 'backup_restore', 'git_commit'], async (job) => {
    if (job.state === 'done') {
      toast.success(`${job.label || '任务'} 完成`)
      if (job.job === 'git_commit') setCommitMsg('')
    } else if (job.state === 'error') {
      toast.error(job.error || '见日志')
    }
    await load()
    await loadGit()
  })

  async function create() {
    const note = await prompt({
      title: '创建备份',
      description: '给这次快照起个备注（可空）',
      placeholder: '如 调仓前',
      presets: SNAP_PRESETS,
      confirmText: '开始备份',
    })
    if (note === null) return
    try {
      await start('backup_create', { note: note || '' }, `备份 ${note || ''}`.trim())
    } catch (e) {
      toast.error(err(e))
    }
  }

  async function show(s) {
    try {
      setView(await api.get(`/api/backup/${encodeURIComponent(s.name)}`))
      setViewOpen(true)
    } catch (e) {
      toast.error(err(e))
    }
  }

  function askRestore(s) {
    setRestoreTarget(s)
    setRestoreCodeOnly('code')
    setRestoreOpen(true)
  }

  async function doRestore() {
    const s = restoreTarget
    setRestoreOpen(false)
    try {
      await start(
        'backup_restore',
        { path: s.path, code_only: restoreCodeOnly === 'code', confirm: true },
        `回档 ${s.name}`,
      )
    } catch (e) {
      toast.error(err(e))
    }
  }

  async function remove(s) {
    const ok = await confirm({
      title: '删除快照',
      description: `删除快照 ${s.name}？此操作不可恢复。`,
      confirmText: '删除',
      destructive: true,
    })
    if (!ok) return
    try {
      const r = await api.del(`/api/backup/${encodeURIComponent(s.name)}`)
      setSnaps(r.snapshots)
      toast.success('已删除')
    } catch (e) {
      toast.error(err(e))
    }
  }

  async function commit() {
    if (!commitMsg.trim()) {
      toast.warning('请填写提交说明')
      return
    }
    try {
      await start('git_commit', { message: commitMsg.trim() }, 'Git 提交')
    } catch (e) {
      toast.error(err(e))
    }
  }

  return (
    <div className="dossier-sheet min-w-0 p-4">
      <Tabs value={tab} onValueChange={setTab}>
        <TabsList variant="line">
          <TabsTrigger value="snap">快照备份 ({snaps.length})</TabsTrigger>
          <TabsTrigger value="git">Git</TabsTrigger>
        </TabsList>

        <TabsContent value="snap" className="pt-3">
          <div className="mb-2 flex flex-wrap items-center gap-2">
            <span className="mono text-[11px] text-muted-foreground">{dir}</span>
            {snaps.length > 0 && (
              <span className="tnum text-[11px] text-muted-foreground">
                · {snaps.length} 份 · 共 {fmtSize(totalSnapSize)}
              </span>
            )}
            <span className="text-[11px] text-muted-foreground sm:ml-auto">
              自动保留最近 {keepLatest} 份，超出清理最旧快照
            </span>
            <Button size="sm" disabled={running} onClick={create}>
              <FolderPlus className="size-3.5" /> 创建备份
            </Button>
            <Button variant="outline" size="sm" onClick={load}>
              <RefreshCw className="size-3.5" /> 刷新
            </Button>
          </div>

          <div className="scroll-thin max-h-[440px] overflow-auto rounded-lg border">
            {snaps.length > 0 ? (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="min-w-[240px]">快照</TableHead>
                    <TableHead className="w-[150px]">时间</TableHead>
                    <TableHead className="min-w-[120px]">备注</TableHead>
                    <TableHead className="w-[90px] text-right">大小</TableHead>
                    <TableHead className="w-[70px] text-right">文件</TableHead>
                    <TableHead className="w-[190px]">操作</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {snaps.map((s) => (
                    <TableRow key={s.name}>
                      <TableCell className="mono">
                        <span className="block max-w-[320px] truncate" title={s.name}>
                          {s.name}
                        </span>
                      </TableCell>
                      <TableCell className="mono text-[11px] text-muted-foreground">
                        {s.date} {s.time}
                      </TableCell>
                      <TableCell>
                        <span className="block max-w-[180px] truncate" title={s.note}>
                          {s.note || '-'}
                        </span>
                      </TableCell>
                      <TableCell className="mono text-right">{fmtSize(s.size)}</TableCell>
                      <TableCell className="mono text-right">{s.files}</TableCell>
                      <TableCell>
                        <Button variant="link" size="xs" className="h-auto p-1" onClick={() => show(s)}>
                          查看
                        </Button>
                        <Button variant="link" size="xs" className="h-auto p-1" disabled={running} onClick={() => askRestore(s)}>
                          回档
                        </Button>
                        <Button variant="link" size="xs" className="h-auto p-1 text-destructive" disabled={running} onClick={() => remove(s)}>
                          删除
                        </Button>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            ) : (
              <div className="py-10 text-center text-[13px] text-muted-foreground">
                <div>暂无快照</div>
                <Button size="sm" variant="outline" className="mt-2" disabled={running} onClick={create}>
                  <FolderPlus className="size-3.5" /> 立即创建备份
                </Button>
              </div>
            )}
          </div>

          <p className="mt-2 text-[11.5px] leading-relaxed text-muted-foreground">
            快照为整个应用目录的 tar.gz，包含 data/（行情、缓存、台账）和 config/，排除 归档/、依赖、运行时与构建产物；回档前会自动先做一份「回档前自动」快照。
            外置硬盘曾出现 NTFS 损坏，建议快照与数据不放在同一物理盘，拔盘前务必「安全弹出」。
          </p>
        </TabsContent>

        <TabsContent value="git" className="pt-3">
          {git?.available ? (
            <>
              <div className="mb-2 flex flex-wrap items-center gap-2">
                <Badge className="pill-down border-transparent" variant="outline">
                  git 可用
                </Badge>
                <span className="mono text-[11px] text-muted-foreground">{git.path}</span>
                {git.repo && (
                  <span className="text-[12px] text-muted-foreground">
                    分支 <b className="text-foreground">{git.branch}</b>
                  </span>
                )}
                <Button variant="ghost" size="xs" className="ml-auto" onClick={loadGit}>
                  <RefreshCw className="size-3" /> 刷新状态
                </Button>
              </div>
              {!git.repo && (
                <Alert className="mb-2">
                  <AlertTitle>当前目录不是 Git 仓库</AlertTitle>
                  <AlertDescription>可以先 git init，也可以继续用快照备份。</AlertDescription>
                </Alert>
              )}
              <div className="grid gap-4 lg:grid-cols-2">
                <div>
                  <div className="section-title mb-1.5">
                    提交 <span className="extra">git add -A && git commit</span>
                  </div>
                  <Textarea
                    rows={3}
                    value={commitMsg}
                    onChange={(e) => setCommitMsg(e.target.value)}
                    placeholder="提交说明"
                    className="text-[12px]"
                  />
                  <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                    {COMMIT_PRESETS.map((p) => (
                      <button
                        key={p}
                        type="button"
                        onClick={() => setCommitMsg(p)}
                        className="rounded-md border bg-muted/40 px-2 py-0.5 text-[11px] text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
                      >
                        {p}
                      </button>
                    ))}
                    <Button size="sm" className="ml-auto" disabled={running || !git.repo} onClick={commit}>
                      提交
                    </Button>
                  </div>
                  <div className="section-title mt-3 mb-1">
                    变更 <span className="extra">{(git.status || []).length} 项</span>
                  </div>
                  <pre className="scroll-thin mono max-h-[200px] overflow-auto rounded-lg bg-muted/40 p-2 text-[11px] leading-relaxed">
                    {(git.status || []).join('\n') || '（干净）'}
                  </pre>
                </div>
                <div>
                  <div className="section-title mb-1">最近提交</div>
                  <pre className="scroll-thin mono max-h-[300px] overflow-auto rounded-lg bg-muted/40 p-2 text-[11px] leading-relaxed">
                    {(git.log || []).join('\n') || '（无提交）'}
                  </pre>
                </div>
              </div>
            </>
          ) : (
            <Alert>
              <AlertTitle>未检测到 git</AlertTitle>
              <AlertDescription>
                Git 为可选功能，不随包捆绑。把 git 放到 PATH，或放到 &lt;程序目录&gt;/runtime/git/（cmd/git.exe），刷新页面即可。
              </AlertDescription>
            </Alert>
          )}
        </TabsContent>
      </Tabs>

      <Dialog open={viewOpen} onOpenChange={setViewOpen}>
        <DialogContent className="sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle className="mono text-[13px]">{view?.name}</DialogTitle>
            <DialogDescription>{view ? `${view.files} 个文件` : ''}</DialogDescription>
          </DialogHeader>
          <div className="scroll-thin max-h-[260px] overflow-auto rounded-lg border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>目录</TableHead>
                  <TableHead className="w-[90px] text-right">文件数</TableHead>
                  <TableHead className="w-[100px] text-right">大小</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {(view?.groups || []).map((g) => (
                  <TableRow key={g.top}>
                    <TableCell className="mono">{g.top}</TableCell>
                    <TableCell className="mono text-right">{g.count}</TableCell>
                    <TableCell className="mono text-right">{fmtSize(g.size)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <div className="section-title">
            代码文件 <span className="extra">{view?.code?.length || 0} 个</span>
          </div>
          <pre className="scroll-thin mono max-h-[160px] overflow-auto text-[11px] leading-relaxed text-muted-foreground">
            {(view?.code || []).map((c) => c.name).join('\n')}
          </pre>
        </DialogContent>
      </Dialog>

      <Dialog open={restoreOpen} onOpenChange={setRestoreOpen}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>回档 {restoreTarget?.name || ''}</DialogTitle>
          </DialogHeader>
          <Alert variant="destructive">
            <AlertTitle>回档会覆盖同名文件</AlertTitle>
            <AlertDescription>用快照内容覆盖程序目录下的同名文件；回档前会自动创建一份新快照。</AlertDescription>
          </Alert>
          <RadioGroup value={restoreCodeOnly} onValueChange={setRestoreCodeOnly} className="gap-2">
            <label className="flex cursor-pointer items-center gap-2 text-[12px]">
              <RadioGroupItem value="code" /> 仅代码与配置（跳过 data/ 数据目录）
            </label>
            <label className="flex cursor-pointer items-center gap-2 text-[12px]">
              <RadioGroupItem value="all" /> 代码 + 数据
            </label>
          </RadioGroup>
          <DialogFooter>
            <Button variant="outline" onClick={() => setRestoreOpen(false)}>
              取消
            </Button>
            <Button variant="destructive" onClick={doRestore}>
              确认回档
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
