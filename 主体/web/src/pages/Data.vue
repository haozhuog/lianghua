<script setup>
import { ref, computed, onMounted, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, err, fmtSize, fmtTime, ODDS_LABELS } from '../api'
import { useApp } from '../store'
import KLineChart from '../components/KLineChart.vue'

const store = useApp()
const status = ref(null)
const loading = ref(false)
const search = ref('')
const cache = ref(null)
const cacheOpen = ref(false)
const tree = ref(null)
const treeOpen = ref(false)
const kline = ref(null)
const klineOpen = ref(false)

const items = computed(() => {
  const s = search.value.trim()
  const all = status.value?.items || []
  if (!s) return all
  return all.filter((i) => i.code.includes(s) || i.name.includes(s))
})

async function load() {
  loading.value = true
  try {
    status.value = await api.get('/api/data/status')
  } catch (e) {
    ElMessage.error(err(e))
  } finally {
    loading.value = false
  }
}

async function openKline(row) {
  try {
    kline.value = await api.get(`/api/kline?code=${row.code}&days=120`)
    klineOpen.value = true
  } catch (e) {
    ElMessage.error(err(e))
  }
}

async function run(job, label, args = {}) {
  try {
    await store.start(job, args, label)
  } catch (e) {
    ElMessage.error(err(e))
  }
}

async function clearCache() {
  try {
    await ElMessageBox.confirm('清空 data/cache 下的复权缓存？（保留前向记录、盯盘状态、历史信号）', '清空缓存', { type: 'warning' })
  } catch {
    return
  }
  await run('clear_cache', '清空缓存')
}

async function clearData() {
  try {
    await ElMessageBox.confirm(`将删除 data/ETF 下全部 ${status.value?.count ?? ''} 只 CSV，之后需要重新抓取。确定？`, '清空数据', { type: 'error', confirmButtonText: '确定清空' })
    await ElMessageBox.confirm('二次确认：此操作不可恢复，建议先在「备份」页创建快照。', '再次确认', { type: 'error', confirmButtonText: '我已知晓，继续清空' })
  } catch {
    return
  }
  try {
    const t = await api.post('/api/data/clear-data', { confirm: true })
    store.attach(t.id)
  } catch (e) {
    ElMessage.error(err(e))
  }
}

async function showCache() {
  try {
    cache.value = await api.get('/api/data/cache')
    cacheOpen.value = true
  } catch (e) {
    ElMessage.error(err(e))
  }
}

async function showTree() {
  try {
    tree.value = await api.get('/api/data/tree')
    treeOpen.value = true
  } catch (e) {
    ElMessage.error(err(e))
  }
}

function adjType(a) {
  return a === 'hfq' ? 'success' : a ? 'warning' : 'info'
}

let handled = ''
watch(() => [store.current?.id, store.current?.state], async ([id, state]) => {
  if (!id || !state || id === handled) return
  if (!['fetch_data', 'clear_cache', 'clear_data'].includes(store.current?.job)) return
  if (!['done', 'error', 'cancelled'].includes(state)) return
  handled = id
  if (state === 'done') ElMessage.success(`${store.current.label} 完成`)
  else if (state === 'error') ElMessage.error(`${store.current.label} 失败：${store.current.error || '见日志'}`)
  await load()
})

onMounted(load)
</script>

<template>
  <div class="page">
    <div class="kpi-row">
      <div class="kpi"><div class="label">ETF 数量</div><div class="value">{{ status?.count ?? '-' }}</div><div class="sub">{{ status?.total_rows ?? '-' }} 行 K 线</div></div>
      <div class="kpi"><div class="label">最新日期</div><div class="value">{{ status?.latest_date ?? '-' }}</div><div class="sub">最早 {{ status?.oldest_date ?? '-' }}</div></div>
      <div class="kpi"><div class="label">数据目录</div><div class="value" style="font-size: 13px; word-break: break-all">{{ status?.etf_dir ?? '-' }}</div><div class="sub">{{ fmtSize(status?.sizes?.etf || (status ? status.total_rows * 70 : null)) }}</div></div>
      <div class="kpi"><div class="label">缓存</div><div class="value" style="font-size: 18px">{{ fmtSize(status?.cache_size) }}</div><div class="sub">qfq 复权缓存等</div></div>
    </div>

    <div class="card">
      <div class="row">
        <el-input v-model="search" placeholder="搜索代码 / 名称" clearable style="width: 220px" size="small" />
        <el-button type="primary" size="small" :disabled="store.running" @click="run('fetch_data', '抓取数据')">
          <el-icon><Download /></el-icon> 抓取数据
        </el-button>
        <el-button size="small" @click="load">刷新状态</el-button>
        <el-button size="small" @click="showCache">查看缓存</el-button>
        <el-button size="small" @click="showTree">查看结构</el-button>
        <el-button size="small" type="warning" plain :disabled="store.running" @click="clearCache">清空缓存</el-button>
        <el-button size="small" type="danger" plain :disabled="store.running" @click="clearData">清空数据</el-button>
        <span class="grow"></span>
        <span class="dim">点击行查看 K 线</span>
      </div>
      <el-table :data="items" size="small" height="calc(100vh - 275px)" v-loading="loading"
                @row-click="openKline" class="clickable">
        <el-table-column prop="code" label="代码" width="80" class-name="mono" sortable />
        <el-table-column prop="name" label="名称" min-width="140" show-overflow-tooltip />
        <el-table-column prop="rows" label="行数" width="80" align="right" sortable />
        <el-table-column prop="first" label="起始" width="105" sortable />
        <el-table-column prop="last" label="最新" width="105" sortable />
        <el-table-column label="复权" width="70">
          <template #default="{ row }">
            <el-tag size="small" effect="plain" :type="adjType(row.adjusted)">{{ row.adjusted || '无' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="大小" width="80" align="right">
          <template #default="{ row }">{{ fmtSize(row.size) }}</template>
        </el-table-column>
        <el-table-column label="更新时间" width="162">
          <template #default="{ row }">{{ fmtTime(row.mtime) }}</template>
        </el-table-column>
      </el-table>
    </div>

    <el-dialog v-model="klineOpen" :title="`${kline?.name || ''} ${kline?.code || ''}`" width="82%" top="4vh" destroy-on-close>
      <KLineChart v-if="kline" :k="kline" :height="520" />
      <div v-if="kline?.plan" class="dim" style="margin-top: 6px">
        买点 {{ kline.plan.price }} · 止损 {{ kline.plan.stop_loss }} · 目标 {{ kline.plan.target_price }} · 赔率 {{ kline.plan.odds == null ? '-' : Number(kline.plan.odds).toFixed(2) }}
        <span v-if="kline.plan.odds_basis" class="muted small">（{{ ODDS_LABELS[kline.plan.odds_basis] || kline.plan.odds_basis }}）</span>
      </div>
    </el-dialog>

    <el-dialog v-model="cacheOpen" title="缓存目录" width="70%">
      <div class="dim" style="margin-bottom: 8px">{{ cache?.dir }} · 共 {{ fmtSize(cache?.size) }}</div>
      <el-table :data="cache?.entries || []" size="small" max-height="480">
        <el-table-column label="名称" min-width="200">
          <template #default="{ row }"><el-icon style="vertical-align: -2px"><component :is="row.is_dir ? 'Folder' : 'Document'" /></el-icon> {{ row.name }}</template>
        </el-table-column>
        <el-table-column label="文件数" width="90" align="right" prop="files" />
        <el-table-column label="大小" width="100" align="right">
          <template #default="{ row }">{{ fmtSize(row.size) }}</template>
        </el-table-column>
        <el-table-column label="修改时间" width="160">
          <template #default="{ row }">{{ fmtTime(row.mtime) }}</template>
        </el-table-column>
      </el-table>
    </el-dialog>

    <el-dialog v-model="treeOpen" title="目录结构" width="78%">
      <el-tabs>
        <el-tab-pane v-for="sec in ['data', 'archive', 'config']" :key="sec" :label="sec" :name="sec">
          <div class="dim" style="margin-bottom: 8px">{{ tree?.[sec]?.dir }}</div>
          <el-table :data="tree?.[sec]?.children || []" size="small" max-height="420">
            <el-table-column label="名称" min-width="200">
              <template #default="{ row }"><el-icon style="vertical-align: -2px"><component :is="row.is_dir ? 'Folder' : 'Document'" /></el-icon> {{ row.name }}</template>
            </el-table-column>
            <el-table-column label="文件数" width="90" align="right" prop="files" />
            <el-table-column label="大小" width="100" align="right">
              <template #default="{ row }">{{ fmtSize(row.size) }}</template>
            </el-table-column>
            <el-table-column label="修改时间" width="160">
              <template #default="{ row }">{{ fmtTime(row.mtime) }}</template>
            </el-table-column>
          </el-table>
        </el-tab-pane>
      </el-tabs>
    </el-dialog>
  </div>
</template>

<style>
.clickable .el-table__row { cursor: pointer; }
</style>
