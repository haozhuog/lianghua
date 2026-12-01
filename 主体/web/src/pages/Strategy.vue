<script setup>
import { ref, computed, onMounted, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { api, err, fmtNum, oddsLabel } from '../api'
import { useApp } from '../store'
import KLineChart from '../components/KLineChart.vue'
import PoolTable from '../components/PoolTable.vue'
import Gauge from '../components/Gauge.vue'

const store = useApp()
const last = ref(null)
const hist = ref({ days: [] })
const capital = ref(3000)
const push = ref(true)
const selected = ref('')
const kline = ref(null)
const loadingK = ref(false)
const tab = ref('rec')
const histOpen = ref(false)

const pool = computed(() => (tab.value === 'rec' ? last.value?.rec : last.value?.watch) || [])
const plan = computed(() => {
  const all = [...(last.value?.watch || []), ...(last.value?.rec || [])]
  return all.find((s) => String(s.code) === selected.value) || null
})
const buyDetail = computed(() => {
  const d = plan.value?.buy_detail
  if (!d) return []
  if (Array.isArray(d)) return d.map((x) => [String(x), ''])
  return Object.entries(d).map(([k, v]) => [k, typeof v === 'object' ? JSON.stringify(v) : String(v)])
})

async function load() {
  try {
    last.value = await api.get('/api/strategy/last-run')
  } catch {
    last.value = null
  }
  try {
    hist.value = await api.get('/api/strategy/history?days=20')
  } catch {
    hist.value = { days: [] }
  }
  if (last.value) {
    const all = [...(last.value.rec || []), ...(last.value.watch || [])]
    const cur = selected.value ? all.find((s) => String(s.code) === selected.value) : null
    if (cur) {
      await select(cur)
    } else {
      const first = last.value.rec?.[0] || last.value.watch?.[0]
      if (first) await select(first)
      else {
        selected.value = ''
        kline.value = null
      }
    }
  } else {
    selected.value = ''
    kline.value = null
  }
}

async function select(row) {
  selected.value = String(row.code)
  loadingK.value = true
  try {
    kline.value = await api.get(`/api/kline?code=${selected.value}&days=120`)
  } catch (e) {
    kline.value = null
    ElMessage.error(err(e))
  } finally {
    loadingK.value = false
  }
}

async function loadSettings() {
  try {
    const s = await api.get('/api/settings')
    capital.value = s.capital
  } catch {}
}

async function saveCapital() {
  try {
    const s = await api.put('/api/settings', { capital: Number(capital.value) })
    capital.value = s.capital
    ElMessage.success(`资金已设为 ${s.capital}`)
  } catch (e) {
    ElMessage.error(err(e))
  }
}

async function run() {
  try {
    await store.start('strategy2', { push: push.value }, '运行策略2')
  } catch (e) {
    ElMessage.error(err(e))
  }
}

async function pushNow() {
  try {
    await store.start('push_last', {}, '手动推送')
  } catch (e) {
    ElMessage.error(err(e))
  }
}

let handled = ''
watch(() => [store.current?.id, store.current?.state], async ([id, state]) => {
  if (!id || !state || id === handled) return
  if (!['strategy2', 'push_last'].includes(store.current?.job)) return
  if (!['done', 'error', 'cancelled'].includes(state)) return
  handled = id
  if (state === 'done') {
    ElMessage.success(store.current.job === 'push_last' ? '推送完成' : '策略2 完成')
    if (store.current.job === 'strategy2') {
      await load()
    }
  } else if (state === 'error') {
    ElMessage.error(`${store.current.label} 失败：${store.current.error || '见日志'}`)
  }
})

onMounted(() => {
  load()
  loadSettings()
})
</script>

<template>
  <div class="page">
    <div class="card row">
      <span class="dim">资金</span>
      <el-input-number v-model="capital" :min="100" :max="100000000" :step="500" size="small" controls-position="right" style="width: 130px" />
      <el-button size="small" @click="saveCapital">保存</el-button>
      <el-divider direction="vertical" />
      <el-checkbox v-model="push">完成后微信推送</el-checkbox>
      <el-button type="primary" size="small" :disabled="store.running" @click="run">
        <el-icon><VideoPlay /></el-icon> 运行策略2
      </el-button>
      <el-button size="small" :disabled="store.running || !last" @click="pushNow">手动推送</el-button>
      <span class="grow"></span>
      <span class="dim" v-if="last">上次运行 {{ last.time }} · {{ last.strategy }}</span>
      <span class="dim" v-else>还没有运行记录</span>
    </div>

    <div class="row" style="align-items: stretch">
      <div class="card" style="width: 230px">
        <Gauge :value="last?.senti ?? 0" title="市场情绪" :height="140" />
      </div>
      <div class="card" style="width: 230px">
        <Gauge :value="last?.score ?? 0" title="市场评分" :height="140" />
      </div>
      <div class="card grow">
        <div class="section-title">说明 <span class="extra">评分来自 strategy2.analyze_all；两池按 pool_manager.split_pools 切分</span></div>
        <div class="dim" style="line-height: 1.8">
          观察池 = 近期出现过信号、等待回踩的标的；推荐池 = 今日满足均线反转条件、可按计划买入的标的。<br />
          点击表格行在右侧查看 K 线（含买点 / 止损 / 目标线）与计划详情。
        </div>
      </div>
    </div>

    <div class="row" style="align-items: flex-start">
      <div class="card" style="flex: 0 0 46%; min-width: 500px">
        <el-tabs v-model="tab">
          <el-tab-pane :label="`推荐池 (${last?.rec?.length ?? 0})`" name="rec" />
          <el-tab-pane :label="`观察池 (${last?.watch?.length ?? 0})`" name="watch" />
        </el-tabs>
        <PoolTable v-if="last" :items="pool" :kind="tab" :selected="selected" :height="300" @select="select" />
        <el-empty v-else description="还没有策略结果，点击「运行策略2」" :image-size="60" />
      </div>
      <div class="card" style="flex: 1; min-width: 420px">
        <div class="section-title">
          {{ plan?.name || '' }} {{ selected }}
          <span class="extra">
            <el-button v-if="last" size="small" text @click="histOpen = true">历史信号</el-button>
          </span>
        </div>
        <div v-loading="loadingK">
          <KLineChart v-if="kline" :k="kline" :height="300" />
          <el-empty v-else description="选择表格中的一行查看 K 线" :image-size="60" />
        </div>
        <el-descriptions v-if="plan" :column="4" size="small" border style="margin-top: 10px">
          <el-descriptions-item label="买点">{{ fmtNum(plan.price) }}</el-descriptions-item>
          <el-descriptions-item label="止损"><span class="down">{{ fmtNum(plan.stop_loss) }}</span></el-descriptions-item>
          <el-descriptions-item label="目标"><span class="up">{{ fmtNum(plan.target_price) }}</span></el-descriptions-item>
          <el-descriptions-item label="赔率">
            {{ fmtNum(plan.odds, 2) }}
            <span v-if="plan.odds_basis" class="muted small">（{{ oddsLabel(plan.odds_basis) }}）</span>
          </el-descriptions-item>
          <el-descriptions-item label="买分">{{ fmtNum(plan.buy_score, 1) }}</el-descriptions-item>
          <el-descriptions-item label="评分">{{ fmtNum(plan.score, 1) }}</el-descriptions-item>
          <el-descriptions-item label="等级">{{ plan.level || '-' }}</el-descriptions-item>
          <el-descriptions-item label="条件">{{ plan.satisfied ?? '-' }}/{{ plan.cond_total ?? '-' }}</el-descriptions-item>
        </el-descriptions>
        <div v-if="plan?.extra_info" class="card" style="margin-top: 8px; padding: 8px; background: var(--panel2)">
          <b>备注：</b>{{ plan.extra_info }}
        </div>
        <div v-if="buyDetail.length" class="card" style="margin-top: 8px; padding: 8px; background: var(--panel2)">
          <b>买点说明：</b>
          <div v-for="[k, v] in buyDetail" :key="k" class="mono dim" style="font-size: 12px">{{ k }}{{ v ? '：' + v : '' }}</div>
        </div>
      </div>
    </div>

    <el-dialog v-model="histOpen" title="历史信号（策略2）" width="60%">
      <el-table :data="hist.days" size="small" max-height="480">
        <el-table-column prop="date" label="日期" width="120" />
        <el-table-column label="信号">
          <template #default="{ row }">
            <el-tag v-for="c in row.codes" :key="c" size="small" effect="plain" style="margin: 2px" class="mono">{{ c }}</el-tag>
          </template>
        </el-table-column>
      </el-table>
    </el-dialog>
  </div>
</template>
