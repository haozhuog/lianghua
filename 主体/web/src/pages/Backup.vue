<script setup>
import { ref, onMounted, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, err, fmtSize } from '../api'
import { useApp } from '../store'

const store = useApp()
const tab = ref('snap')
const snaps = ref([])
const dir = ref('')
const keepLatest = ref(5)
const git = ref(null)
const commitMsg = ref('')
const view = ref(null)
const viewOpen = ref(false)
const restoreTarget = ref(null)
const restoreCodeOnly = ref(false)
const restoreOpen = ref(false)

async function load() {
  try {
    const r = await api.get('/api/backup')
    snaps.value = r.snapshots
    dir.value = r.dir
    keepLatest.value = r.keep_latest
  } catch (e) {
    ElMessage.error(err(e))
  }
}

async function loadGit() {
  try {
    git.value = await api.get('/api/git/status')
  } catch (e) {
    ElMessage.error(err(e))
  }
}

async function create() {
  let note
  try {
    const r = await ElMessageBox.prompt('给这次快照起个备注（可空）', '创建备份', {
      inputPlaceholder: '如 调仓前', inputValue: '', confirmButtonText: '开始备份',
    })
    note = r.value
  } catch {
    return
  }
  try {
    await store.start('backup_create', { note: note || '' }, `备份 ${note || ''}`.trim())
  } catch (e) {
    ElMessage.error(err(e))
  }
}

async function show(s) {
  try {
    view.value = await api.get(`/api/backup/${encodeURIComponent(s.name)}`)
    viewOpen.value = true
  } catch (e) {
    ElMessage.error(err(e))
  }
}

function askRestore(s) {
  restoreTarget.value = s
  restoreCodeOnly.value = true
  restoreOpen.value = true
}

async function doRestore() {
  const s = restoreTarget.value
  restoreOpen.value = false
  try {
    await store.start('backup_restore', { path: s.path, code_only: restoreCodeOnly.value, confirm: true }, `回档 ${s.name}`)
  } catch (e) {
    ElMessage.error(err(e))
  }
}

async function remove(s) {
  try {
    await ElMessageBox.confirm(`删除快照 ${s.name}？此操作不可恢复。`, '删除快照', { type: 'warning' })
  } catch {
    return
  }
  try {
    const r = await api.del(`/api/backup/${encodeURIComponent(s.name)}`)
    snaps.value = r.snapshots
    ElMessage.success('已删除')
  } catch (e) {
    ElMessage.error(err(e))
  }
}

async function commit() {
  if (!commitMsg.value.trim()) return ElMessage.warning('请填写提交说明')
  try {
    await store.start('git_commit', { message: commitMsg.value.trim() }, 'Git 提交')
  } catch (e) {
    ElMessage.error(err(e))
  }
}

let handled = ''
watch(() => [store.current?.id, store.current?.state], async ([id, state]) => {
  if (!id || !state || id === handled) return
  if (!['backup_create', 'backup_restore', 'git_commit'].includes(store.current?.job)) return
  if (!['done', 'error', 'cancelled'].includes(state)) return
  handled = id
  if (state === 'done') {
    ElMessage.success(`${store.current.label || '任务'} 完成`)
    if (store.current.job === 'git_commit') commitMsg.value = ''
  } else if (state === 'error') ElMessage.error(store.current.error || '见日志')
  await load()
  await loadGit()
})

watch(tab, (t) => t === 'git' && loadGit())
onMounted(load)
</script>

<template>
  <div class="page">
    <el-tabs v-model="tab" class="card">
      <el-tab-pane label="快照备份" name="snap">
        <div class="row" style="margin-bottom: 10px">
          <span class="dim mono">{{ dir }}</span>
          <span class="grow"></span>
          <span class="dim">创建备份时自动保留最近 {{ keepLatest }} 份，超出后清理最旧快照</span>
          <el-button type="primary" size="small" :disabled="store.running" @click="create">
            <el-icon><FolderAdd /></el-icon> 创建备份
          </el-button>
          <el-button size="small" @click="load">刷新</el-button>
        </div>
        <el-table :data="snaps" size="small" empty-text="暂无快照">
          <el-table-column prop="name" label="快照" min-width="260" class-name="mono" show-overflow-tooltip />
          <el-table-column label="时间" width="150">
            <template #default="{ row }">{{ row.date }} {{ row.time }}</template>
          </el-table-column>
          <el-table-column prop="note" label="备注" min-width="120" show-overflow-tooltip />
          <el-table-column label="大小" width="90" align="right">
            <template #default="{ row }">{{ fmtSize(row.size) }}</template>
          </el-table-column>
          <el-table-column prop="files" label="文件" width="70" align="right" />
          <el-table-column label="操作" width="200">
            <template #default="{ row }">
              <el-button size="small" text @click="show(row)">查看</el-button>
              <el-button size="small" text type="primary" @click="askRestore(row)">回档</el-button>
              <el-button size="small" text type="danger" @click="remove(row)">删除</el-button>
            </template>
          </el-table-column>
        </el-table>
        <div class="dim" style="margin-top: 8px; font-size: 12px">
          快照为整个应用目录的 tar.gz，包含 data/（行情、缓存、台账）和 config/，排除 归档/、依赖、运行时与构建产物；回档前会自动先做一份「回档前自动」快照。
          外置硬盘曾出现 NTFS 损坏，建议快照与数据不放在同一物理盘，拔盘前务必「安全弹出」。
        </div>
      </el-tab-pane>

      <el-tab-pane label="Git" name="git">
        <template v-if="git && git.available">
          <div class="row" style="margin-bottom: 8px">
            <el-tag effect="dark" type="success">git 可用</el-tag>
            <span class="mono dim">{{ git.path }}</span>
            <span v-if="git.repo">分支 <b>{{ git.branch }}</b></span>
          </div>
          <el-alert v-if="!git.repo" type="warning" :closable="false" title="当前目录不是 Git 仓库" style="margin-bottom: 8px" />
          <div class="row" style="align-items: flex-start">
            <div style="flex: 1; min-width: 300px">
              <div class="section-title">提交 <span class="extra">git add -A && git commit</span></div>
              <el-input v-model="commitMsg" type="textarea" :rows="3" placeholder="提交说明" />
              <div style="margin-top: 8px; text-align: right">
                <el-button type="primary" size="small" :disabled="store.running || !git.repo" @click="commit">提交</el-button>
              </div>
              <div class="section-title" style="margin-top: 12px">变更 <span class="extra">{{ git.status.length }} 项</span></div>
              <pre class="mono" style="font-size: 12px; max-height: 200px; overflow: auto; margin: 0">{{ git.status.join('\n') || '（干净）' }}</pre>
            </div>
            <div style="flex: 1; min-width: 300px">
              <div class="section-title">最近提交</div>
              <pre class="mono" style="font-size: 12px; max-height: 300px; overflow: auto; margin: 0">{{ git.log.join('\n') }}</pre>
            </div>
          </div>
        </template>
        <el-alert v-else type="info" :closable="false" show-icon
                  title="未检测到 git"
                  description="Git 为可选功能，不随包捆绑。把 git 放到 PATH，或放到 <程序目录>/runtime/git/（cmd/git.exe），刷新页面即可。" />
      </el-tab-pane>
    </el-tabs>

    <el-dialog v-model="viewOpen" :title="view?.name" width="720px">
      <div v-if="view" class="dim" style="margin-bottom: 8px">{{ view.files }} 个文件</div>
      <el-table v-if="view" :data="view.groups" size="small" max-height="260">
        <el-table-column prop="top" label="目录" min-width="200" class-name="mono" />
        <el-table-column prop="count" label="文件数" width="90" align="right" />
        <el-table-column label="大小" width="100" align="right">
          <template #default="{ row }">{{ fmtSize(row.size) }}</template>
        </el-table-column>
      </el-table>
      <div v-if="view" class="section-title" style="margin-top: 12px">代码文件 <span class="extra">{{ view.code.length }} 个</span></div>
      <pre v-if="view" class="mono dim" style="font-size: 12px; max-height: 160px; overflow: auto">{{ view.code.map((c) => c.name).join('\n') }}</pre>
    </el-dialog>

    <el-dialog v-model="restoreOpen" :title="`回档 ${restoreTarget?.name || ''}`" width="520px">
      <el-alert type="warning" :closable="false" show-icon style="margin-bottom: 12px"
                title="回档会用快照内容覆盖程序目录下的同名文件（回档前会自动创建一份新快照）。" />
      <el-radio-group v-model="restoreCodeOnly">
        <el-radio :value="true">仅代码与配置（跳过 data/ 数据目录）</el-radio>
        <el-radio :value="false">代码 + 数据</el-radio>
      </el-radio-group>
      <template #footer>
        <el-button @click="restoreOpen = false">取消</el-button>
        <el-button type="danger" @click="doRestore">确认回档</el-button>
      </template>
    </el-dialog>
  </div>
</template>
