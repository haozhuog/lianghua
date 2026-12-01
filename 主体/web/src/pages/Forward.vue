<script setup>
import { ref, computed, onMounted, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { api, err, fmtNum, fmtPct } from '../api'
import { useApp } from '../store'

const store = useApp()
const stats = ref(null)
const records = ref({ signals: {}, updated: null })
const filter = ref('all')

const rows = computed(() => {
  const sig = records.value.signals || {}
  const out = []
  Object.keys(sig).sort().reverse().forEach((day) => {
    ;(sig[day] || []).forEach((r, i) => out.push({ ...r, _key: `${day}-${i}`, _idx: i }))
  })
  if (filter.value !== 'all') return out.filter((r) => r.status === filter.value)
  return out
})
const statusType = (s) => ({ open: 'info', stopped: 'danger', targeted: 'success', timeout: 'warning' }[s] || 'info')

async function load() {
  try {
    const s = await api.get('/api/forward/stats')
    records.value = { signals: s.records || {}, updated: s.updated }
    delete s.records
    stats.value = s
  } catch (e) {
    ElMessage.error(err(e))
  }
}

async function fill() {
  try {
    await store.start('forward_fill', {}, '回填前向收益')
  } catch (e) {
    ElMessage.error(err(e))
  }
}

let handled = ''
watch(() => [store.current?.id, store.current?.state], async ([id, state]) => {
  if (!id || !state || id === handled) return
  if (!['forward_fill', 'strategy2'].includes(store.current?.job)) return
  if (!['done', 'error', 'cancelled'].includes(state)) return
  handled = id
  if (state === 'done' && store.current.job === 'forward_fill') ElMessage.success('回填完成')
  if (state === 'error') ElMessage.error(store.current.error || '见日志')
  await load()
})

onMounted(load)
</script>

<template>
  <div class="page">
    <div class="kpi-row">
      <div class="kpi"><div class="label">样本总数</div><div class="value">{{ stats?.total ?? '-' }}</div><div class="sub">未平仓 {{ stats?.open ?? '-' }} · 已平仓 {{ stats?.closed ?? '-' }}</div></div>
      <div class="kpi"><div class="label">胜率</div><div class="value">{{ stats?.win_rate == null ? '-' : fmtPct(stats.win_rate, 1) }}</div><div class="sub">止盈 {{ stats?.targeted ?? 0 }} · 止损 {{ stats?.stopped ?? 0 }} · 超时 {{ stats?.timeout ?? 0 }}</div></div>
      <div class="kpi"><div class="label">平均收益</div><div class="value">{{ stats?.avg_ret == null ? '-' : fmtPct(stats.avg_ret) }}</div><div class="sub">均盈 {{ fmtPct(stats?.avg_win) }} · 均亏 {{ fmtPct(stats?.avg_loss) }}</div></div>
      <div class="kpi"><div class="label">N 日收益</div><div class="value">{{ stats?.avg_Nd == null ? '-' : fmtPct(stats.avg_Nd) }}</div><div class="sub">{{ stats?.n_Nd ?? 0 }} 个样本 · 更新 {{ stats?.updated || '-' }}</div></div>
    </div>

    <div class="card">
      <div class="row" style="margin-bottom: 8px">
        <el-radio-group v-model="filter" size="small">
          <el-radio-button value="all">全部</el-radio-button>
          <el-radio-button value="open">未平仓</el-radio-button>
          <el-radio-button value="targeted">止盈</el-radio-button>
          <el-radio-button value="stopped">止损</el-radio-button>
          <el-radio-button value="timeout">超时</el-radio-button>
        </el-radio-group>
        <span class="grow"></span>
        <el-button type="primary" size="small" :disabled="store.running" @click="fill">
          <el-icon><Refresh /></el-icon> 回填前向收益
        </el-button>
      </div>
      <el-table :data="rows" size="small" max-height="calc(100vh - 330px)">
        <el-table-column prop="date" label="日期" width="105" />
        <el-table-column prop="code" label="代码" width="78" class-name="mono" />
        <el-table-column prop="name" label="名称" min-width="100" show-overflow-tooltip />
        <el-table-column label="池" width="60">
          <template #default="{ row }"><el-tag size="small" :type="row.side === 'rec' ? 'danger' : 'info'" effect="plain">{{ row.side === 'rec' ? '推荐' : '观察' }}</el-tag></template>
        </el-table-column>
        <el-table-column label="入场" width="75" align="right"><template #default="{ row }">{{ fmtNum(row.entry) }}</template></el-table-column>
        <el-table-column label="止损" width="75" align="right"><template #default="{ row }"><span class="down">{{ fmtNum(row.stop) }}</span></template></el-table-column>
        <el-table-column label="目标" width="75" align="right"><template #default="{ row }"><span class="up">{{ fmtNum(row.target) }}</span></template></el-table-column>
        <el-table-column label="状态" width="80">
          <template #default="{ row }"><el-tag size="small" :type="statusType(row.status)" effect="dark">{{ { open: '未平仓', stopped: '止损', targeted: '止盈', timeout: '超时' }[row.status] || row.status }}</el-tag></template>
        </el-table-column>
        <el-table-column label="收益" width="90" align="right">
          <template #default="{ row }"><span :class="row.ret_pct >= 0 ? 'up' : 'down'">{{ fmtPct(row.ret_pct) }}</span></template>
        </el-table-column>
        <el-table-column prop="closed_day" label="平仓日" width="105" />
        <el-table-column label="N 日回填" min-width="160">
          <template #default="{ row }">
            <span class="mono dim" style="font-size: 11px">{{ Object.entries(row.filled || {}).map(([k, v]) => `${k}d:${typeof v === 'object' && v ? fmtPct(v.ret_pct) : v}`).join('  ') }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="extra" label="计划" min-width="220" show-overflow-tooltip />
      </el-table>
    </div>
  </div>
</template>
