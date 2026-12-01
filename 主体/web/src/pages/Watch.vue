<script setup>
import { ref, computed, onMounted, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { api, err, fmtNum, fmtPct, fmtTime } from '../api'
import { useApp } from '../store'
import IntradayChart from '../components/IntradayChart.vue'

const store = useApp()
const codes = ref('')
const interval = ref(60)
const pushAlert = ref(false)
const items = ref([])
const loading = ref(false)
const lastTime = ref(null)
const plans = ref({})

const codeList = computed(() => codes.value.split(/[\s,，;；]+/).filter(Boolean))
const levels = computed(() => {
  const lv = {}
  codeList.value.forEach((c) => {
    const p = plans.value[c]
    if (p) lv[c] = { stop: p.stop_loss, target: p.target_price, name: p.name }
  })
  return lv
})
const looping = computed(() => store.running && store.current?.job === 'watch_loop')

function mergeItems(list) {
  const map = new Map(items.value.filter((x) => !x.error).map((x) => [x.code, x]))
  list.forEach((a) => map.set(a.code, { ...map.get(a.code), ...a }))
  items.value = [...map.values()]
}

async function loadPlans() {
  try {
    const d = await api.get('/api/strategy/last-run')
    const lv = {}
    ;[...(d.watch || []), ...(d.rec || [])].forEach((s) => { lv[String(s.code)] = s })
    plans.value = lv
    if (!codes.value) codes.value = Object.keys(lv).join(', ')
  } catch {}
}

async function refreshOnce() {
  if (!codeList.value.length) return ElMessage.warning('请先填写代码')
  loading.value = true
  try {
    const r = await api.get(`/api/watch?codes=${encodeURIComponent(codeList.value.join(','))}&levels=${encodeURIComponent(JSON.stringify(levels.value))}`)
    mergeItems(r.items)
    lastTime.value = r.time
    const bad = r.items.filter((x) => x.error)
    const staleItems = r.items.filter((x) => x.stale)
    if (r.error) ElMessage.warning(r.error)
    else if (bad.length) ElMessage.warning(bad.map((x) => `${x.code}: ${x.error}`).join('；'))
    else if (staleItems.length) {
      ElMessage.warning(staleItems.map((x) => `${x.code} 使用旧缓存(${x.stale_error || '刷新失败'})`).join('；'))
    }
  } catch (e) {
    ElMessage.error(err(e))
  } finally {
    loading.value = false
  }
}

async function startLoop() {
  if (!codeList.value.length) return ElMessage.warning('请先填写代码')
  try {
    items.value = []
    await store.start('watch_loop', { codes: codeList.value, levels: levels.value, interval: Number(interval.value), push: pushAlert.value }, '持续盯盘')
  } catch (e) {
    ElMessage.error(err(e))
  }
}

function syncFromStore() {
  const list = Object.values(store.watchData || {})
  if (list.length) {
    mergeItems(list.map((x) => ({ ...x.analysis, bars: x.bars })))
    lastTime.value = Date.now() / 1000
  }
}

watch(() => store.watchTick, syncFromStore)

function verdictType(v) {
  const s = String(v || '')
  if (s.includes('买') || s.includes('强')) return 'danger'
  if (s.includes('观望') || s.includes('震')) return 'warning'
  return 'info'
}

onMounted(async () => {
  await loadPlans()
  syncFromStore()
})
</script>

<template>
  <div class="page">
    <div class="card">
      <div class="row">
        <span class="dim">代码</span>
        <el-input v-model="codes" placeholder="多个代码用逗号/空格分隔，默认取策略两池" style="width: 420px" size="small" class="mono" />
        <span class="dim">间隔</span>
        <el-input-number v-model="interval" :min="10" :step="10" size="small" controls-position="right" style="width: 100px" />
        <span class="dim">秒</span>
        <el-checkbox v-model="pushAlert" size="small">微信告警</el-checkbox>
        <el-button type="primary" size="small" :loading="loading" :disabled="store.running" @click="refreshOnce">刷新一次</el-button>
        <el-button type="danger" size="small" :disabled="store.running" @click="startLoop">持续盯盘</el-button>
        <el-button v-if="looping" size="small" @click="store.cancel()">停止</el-button>
        <span class="grow"></span>
        <span class="dim">{{ lastTime ? '更新 ' + fmtTime(lastTime) : '' }} · 止损/目标自动取自策略两池</span>
      </div>
    </div>

    <div v-if="!items.length" class="card dim">尚无数据。点击「刷新一次」拉取 5 分钟分时并按盯盘规则打分，或「持续盯盘」由后台任务轮询。</div>
    <div class="watch-grid">
      <div v-for="a in items" :key="a.code" class="card watch-card">
        <div class="row" style="justify-content: space-between">
          <div><b>{{ a.name || '' }}</b> <span class="mono dim">{{ a.code }}</span></div>
          <el-tag size="small" :type="verdictType(a.verdict)" effect="dark">{{ a.verdict || a.error || '-' }}</el-tag>
        </div>
        <div v-if="a.error" class="dim">{{ a.error }}</div>
        <template v-else>
          <div class="row nums mono">
            <span>现价 <b>{{ fmtNum(a.price) }}</b></span>
            <span :class="a.chg_pct >= 0 ? 'up' : 'down'">{{ fmtPct(a.chg_pct) }}</span>
            <span class="dim">评分 {{ a.score ?? '-' }}</span>
            <span class="dim">{{ [a.orb_state, a.mom_tag].filter(Boolean).join(' · ') }}</span>
            <span class="dim">{{ a.time || '' }}</span>
          </div>
          <div class="row nums mono dim">
            <span>止损 <span class="down">{{ fmtNum(a.stop) }}</span>（{{ fmtPct(a.to_stop) }}）</span>
            <span>目标 <span class="up">{{ fmtNum(a.target) }}</span>（{{ fmtPct(a.to_target) }}）</span>
            <span>VWP偏离 {{ fmtPct(a.vwap_dev) }}</span>
            <span>量比 {{ a.vol_ratio ?? '-' }}</span>
          </div>
          <div v-if="a.mom_tip || a.decline" class="dim" style="font-size: 12px">{{ a.mom_tip }} {{ a.decline }}</div>
          <IntradayChart :bars="a.bars || []" :stop="a.stop" :target="a.target" :prev-close="a.prev_close" :height="180" />
        </template>
      </div>
    </div>
  </div>
</template>

<style scoped>
.watch-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(460px, 1fr)); gap: 12px; }
.watch-card { display: flex; flex-direction: column; gap: 6px; }
.nums { gap: 14px; font-size: 12px; }
</style>
