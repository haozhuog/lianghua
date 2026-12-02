import { useEffect, useMemo, useState } from 'react'
import { Copy, Eye, EyeOff, FolderOpen, RefreshCw } from 'lucide-react'
import { toast } from 'sonner'
import { api, err } from '@/api'
import { useApp } from '@/store'
import { useConfirm } from '@/components/confirm'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'

const EMPTY = { capital: '', daily_time: '', port: '', theme: 'light', pushplus_token: '' }

export default function SettingsPage() {
  const applyThemeDom = useApp((s) => s.applyThemeDom)
  const persistedTheme = useApp((s) => s.persistedTheme)
  const setPersistedTheme = useApp((s) => s.setPersistedTheme)
  const { confirm } = useConfirm()
  const [info, setInfo] = useState(null)
  const [form, setForm] = useState(EMPTY)
  const [selftest, setSelftest] = useState(null)
  const [netCheck, setNetCheck] = useState(false)
  const [testing, setTesting] = useState(false)
  const [showToken, setShowToken] = useState(false)

  function fill(s) {
    setInfo(s)
    setForm({
      capital: s.capital,
      daily_time: s.daily_time,
      port: s.port,
      theme: s.theme || 'light',
      pushplus_token: '',
    })
  }

  useEffect(() => {
    if (!persistedTheme) return
    setInfo((prev) => (prev && prev.theme !== persistedTheme ? { ...prev, theme: persistedTheme } : prev))
    setForm((f) => (f.theme && f.theme !== persistedTheme ? { ...f, theme: persistedTheme } : f))
  }, [persistedTheme])

  const dirty = useMemo(() => {
    if (!info) return false
    return (
      String(form.capital) !== String(info.capital) ||
      String(form.daily_time) !== String(info.daily_time) ||
      String(form.port) !== String(info.port) ||
      String(form.theme) !== String(info.theme || 'light') ||
      form.pushplus_token !== ''
    )
  }, [info, form])

  const passCount = useMemo(() => {
    const list = selftest?.checks || []
    return { ok: list.filter((c) => c.ok).length, total: list.length }
  }, [selftest])

  async function load() {
    try {
      const s = await api.get('/api/settings')
      fill(s)
      setPersistedTheme(s.theme || 'light')
    } catch (e) {
      toast.error(err(e))
    }
  }

  async function runSelftest(net = netCheck) {
    if (testing) return
    setTesting(true)
    try {
      setSelftest(await api.get(`/api/selftest?net=${net ? '1' : '0'}`))
    } catch (e) {
      toast.error(err(e))
    } finally {
      setTesting(false)
    }
  }

  useEffect(() => {
    ;(async () => {
      await load()
      await runSelftest(false)
    })()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  async function save() {
    const capital = Number(form.capital)
    const port = Number(form.port)
    if (!Number.isFinite(capital) || capital < 100 || capital > 100000000) {
      toast.error('资金范围 100 ~ 1 亿')
      return
    }
    if (!Number.isFinite(port) || port < 1024 || port > 65535) {
      toast.error('端口范围 1024 ~ 65535')
      return
    }
    const patch = {
      capital,
      daily_time: form.daily_time,
      port,
      theme: form.theme,
    }
    if (form.pushplus_token !== '') patch.pushplus_token = form.pushplus_token
    try {
      const s = await api.put('/api/settings', patch)
      fill(s)
      applyThemeDom(s.theme)
      setPersistedTheme(s.theme)
      toast.success('已保存（端口在下次启动时生效）')
    } catch (e) {
      toast.error(err(e))
    }
  }

  async function clearToken() {
    const ok = await confirm({
      title: '确认清除 PushPlus Token？',
      description: '将清空 config/secret.json 中已保存的推送密钥，其余未保存表单项会保留。',
      destructive: true,
      confirmText: '清除',
    })
    if (!ok) return
    try {
      const s = await api.put('/api/settings', { pushplus_token: '' })
      setInfo((prev) =>
        prev
          ? {
              ...prev,
              pushplus_configured: s.pushplus_configured,
              pushplus_masked: s.pushplus_masked,
              pushplus_from_env: s.pushplus_from_env,
              pushplus_from_quant_secret: s.pushplus_from_quant_secret,
            }
          : s,
      )
      setForm((f) => ({ ...f, pushplus_token: '' }))
      toast.success('已清除 token')
    } catch (e) {
      toast.error(err(e))
    }
  }

  async function openFolder(target) {
    try {
      const r = await api.post('/api/settings/open-folder', { target })
      toast.success(`已打开 ${r.path}`)
    } catch (e) {
      toast.error(err(e))
    }
  }

  const tokenLocked = info?.pushplus_from_env || info?.pushplus_from_quant_secret

  return (
    <div className="space-y-4">
      <div className="grid items-start gap-4 lg:grid-cols-2">
        <div className="dossier-sheet min-w-0 p-4">
          <div className="mb-3 flex items-center justify-between">
            <div className="section-title">
              参数 <span className="extra">保存到 config/app_config.json</span>
            </div>
            {dirty && (
              <Badge variant="outline" className="pill-warn border-transparent text-[10px]">
                有未保存修改
              </Badge>
            )}
          </div>
          {info && (
            <div className="space-y-2.5">
              <Row label="单笔资金">
                <Input
                  type="number"
                  min={100}
                  max={100000000}
                  step={100}
                  value={form.capital ?? ''}
                  onChange={(e) => setForm({ ...form, capital: e.target.value })}
                  className="mono h-8 w-[140px] text-right"
                />
                <Hint>元 · 策略2 买入份额按此计算</Hint>
              </Row>
              <Row label="每日运行时间">
                <Input
                  type="time"
                  value={form.daily_time || ''}
                  onChange={(e) => setForm({ ...form, daily_time: e.target.value })}
                  className="mono h-8 w-[140px]"
                />
                <Hint>同步到计划任务页</Hint>
              </Row>
              <Row label="端口">
                <Input
                  type="number"
                  min={1024}
                  max={65535}
                  value={form.port ?? ''}
                  onChange={(e) => setForm({ ...form, port: e.target.value })}
                  className="mono h-8 w-[110px] text-right"
                />
                <Hint>占用时自动顺延</Hint>
              </Row>
              <Row label="主题">
                <div className="flex overflow-hidden rounded-lg border bg-input-bg p-0.5">
                  {[
                    ['light', '浅色 · 研报'],
                    ['dark', '暗色 · 夜读'],
                  ].map(([v, label]) => (
                    <button
                      key={v}
                      type="button"
                      onClick={() => {
                        setForm({ ...form, theme: v })
                        applyThemeDom(v)
                      }}
                      className={`h-7 rounded-md px-3 text-[12px] transition-colors ${
                        form.theme === v ? 'bg-card font-medium text-foreground shadow-xs' : 'text-muted-foreground hover:text-foreground'
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </Row>
              <Row label="PushPlus Token">
                <div className="relative flex-1">
                  <Input
                    type={showToken ? 'text' : 'password'}
                    value={form.pushplus_token}
                    onChange={(e) => setForm({ ...form, pushplus_token: e.target.value })}
                    disabled={!!tokenLocked}
                    placeholder={
                      info.pushplus_configured ? `已配置 ${info.pushplus_masked}（留空不改）` : '未配置，填写后保存'
                    }
                    className="mono h-8 pr-8"
                  />
                  {!tokenLocked && (
                    <button
                      type="button"
                      aria-label={showToken ? '隐藏 token' : '显示 token'}
                      title={showToken ? '隐藏 token' : '显示 token'}
                      onClick={() => setShowToken((v) => !v)}
                      className="absolute top-1/2 right-1 -translate-y-1/2 rounded p-1 text-muted-foreground hover:text-foreground"
                    >
                      {showToken ? <EyeOff className="size-3.5" /> : <Eye className="size-3.5" />}
                    </button>
                  )}
                </div>
                {!tokenLocked && info.pushplus_configured && (
                  <Button variant="link" size="xs" className="h-auto p-0 text-destructive" onClick={clearToken}>
                    清除
                  </Button>
                )}
              </Row>
              {tokenLocked && (
                <div className="text-[11px] text-muted-foreground sm:pl-[110px]">
                  {info.pushplus_from_env
                    ? '来自环境变量 PUSHPLUS_TOKEN（只读）'
                    : '来自环境变量 QUANT_SECRET 指定文件（只读）'}
                </div>
              )}
              <div className="flex flex-wrap items-center gap-2 pt-1 sm:pl-[110px]">
                <Button size="sm" onClick={save}>
                  保存
                </Button>
                {dirty && (
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => {
                      fill(info)
                      applyThemeDom(info.theme || 'light')
                    }}
                  >
                    重置
                  </Button>
                )}
                <span className="text-[11px] text-muted-foreground">token 写入 config/secret.json（不随包分发）</span>
              </div>
            </div>
          )}
        </div>

        <div className="dossier-sheet min-w-0 p-4">
          <div className="section-title mb-2">目录</div>
          {info && (
            <div className="overflow-hidden rounded-lg border text-[12px]">
              <DirRow label="程序目录" value={info.home} onOpen={() => openFolder('home')} />
              <DirRow label="数据目录" value={info.data_dir} onOpen={() => openFolder('data')} />
              <DirRow label="ETF 目录" value={info.etf_dir} onOpen={() => openFolder('etf')} />
              <DirRow label="备份目录" value={info.backup_dir} onOpen={() => openFolder('backup')} />
              <DirRow label="配置文件" value={info.config_file} onOpen={() => openFolder('config')} />
              <DirRow label="密钥文件" value={info.secret_file} />
            </div>
          )}
          <div className="section-title mt-3 mb-1.5">关于</div>
          {info && (
            <div className="text-[12px] leading-[1.9] text-muted-foreground">
              版本 <b className="text-foreground">{info.version}</b> · {info.sha} · {info.build_time}
              <br />
              Python {info.python} · PID {info.pid} · {info.frozen ? '桌面版' : '开发态'}
              <br />
              <span className="mono text-[11px]">{info.exe}</span>
              <br />
              静态页面：
              <Badge variant="outline" className={info.static_ok ? 'pill-down border-transparent' : 'pill-up border-transparent'}>
                {info.static_ok ? '正常' : '缺失'}
              </Badge>{' '}
              <span className="mono text-[11px]">{info.static_dir}</span>
            </div>
          )}
        </div>
      </div>

      <div className="dossier-sheet p-4">
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <div className="section-title">
            自检{' '}
            {passCount.total > 0 && (
              <span className="tnum extra">
                {passCount.ok}/{passCount.total} 通过
              </span>
            )}
          </div>
          <span className="ml-auto flex items-center gap-2 text-[12px] text-muted-foreground">
            <Checkbox checked={netCheck} onCheckedChange={(v) => setNetCheck(!!v)} />
            包含网络检查（动态 ETF 列表）
            <Button variant="outline" size="sm" disabled={testing} onClick={() => runSelftest()}>
              <RefreshCw className={`size-3.5 ${testing ? 'animate-spin' : ''}`} /> 重新自检
            </Button>
          </span>
        </div>
        <div className="rounded-lg border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-[76px]">结果</TableHead>
                <TableHead className="w-[190px]">检查项</TableHead>
                <TableHead>详情</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {testing && !selftest?.checks?.length ? (
                <TableRow>
                  <TableCell colSpan={3} className="py-6 text-center text-[12px] text-muted-foreground">
                    正在自检…
                  </TableCell>
                </TableRow>
              ) : (
                (selftest?.checks || []).map((c) => (
                  <TableRow key={c.name}>
                    <TableCell>
                      <Badge variant="outline" className={c.ok ? 'pill-down border-transparent' : 'pill-up border-transparent'}>
                        {c.ok ? '通过' : '失败'}
                      </Badge>
                    </TableCell>
                    <TableCell>{c.name}</TableCell>
                    <TableCell className="mono text-[11px] whitespace-normal text-muted-foreground">{c.detail}</TableCell>
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </div>
      </div>
    </div>
  )
}

function Row({ label, children }) {
  return (
    <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-[100px_minmax(0,1fr)] sm:items-center sm:gap-2">
      <Label className="text-[12px] font-normal text-muted-foreground">{label}</Label>
      <div className="flex min-w-0 flex-wrap items-center gap-2">{children}</div>
    </div>
  )
}

function Hint({ children }) {
  return <span className="text-[11px] text-muted-foreground">{children}</span>
}

function DirRow({ label, value, onOpen }) {
  return (
    <div className="flex items-center gap-1.5 border-b px-2.5 py-1.5 last:border-b-0">
      <span className="w-[72px] shrink-0 text-[11px] text-muted-foreground">{label}</span>
      <span className="mono min-w-0 flex-1 truncate text-[11px]" title={value}>
        {value || '-'}
      </span>
      {value && (
        <Button
          variant="ghost"
          size="icon-xs"
          aria-label={`复制${label}路径`}
          title="复制路径"
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(value)
              toast.success('已复制路径')
            } catch {
              toast.error('复制失败')
            }
          }}
        >
          <Copy className="size-3" />
        </Button>
      )}
      {onOpen && (
        <Button variant="ghost" size="icon-xs" aria-label={`打开${label}`} onClick={onOpen} title="打开文件夹">
          <FolderOpen className="size-3.5" />
        </Button>
      )}
    </div>
  )
}
