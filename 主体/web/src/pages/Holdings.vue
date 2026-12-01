<script setup>
import { ref, reactive, computed, onMounted, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { api, err, fmtNum, fmtPct, today } from '../api'
import { useApp } from '../store'

const store = useApp()
const data = ref({ holdings: {}, closed: {}, checks: [] })
const loading = ref(false)
const buyForm = reactive({ code: '', price: null, shares: null, day: today(), note: '', name: '' })
const sellForm = reactive({ code: '', price: null, day: today(), note: '' })

const checks = computed(() => data.value.checks || [])
const holdingRows = computed(() => Object.entries(data.value.holdings || {}).map(([code, h]) => ({ code, ...h })))
const holdingKeys = computed(() => {
  const s = new Set()
  holdingRows.value.forEach((r) => Object.keys(r).forEach((k) => k !== 'code' && s.add(k)))
  return [...s]
})

async function load(check = true) {
  loading.value = true
  try {
    data.value = await api.get(`/api/holdings?check=${check}`)
  } catch (e) {
    ElMessage.error(err(e))
  } finally {
    loading.value = false
  }
}

async function doBuy() {
  try {
    const r = await api.post('/api/holdings/buy', { ...buyForm, price: Number(buyForm.price), shares: Number(buyForm.shares) })
    ElMessage.success(r.msg)
    Object.assign(buyForm, { code: '', price: null, shares: null, note: '', name: '' })
    await load(true)
  } catch (e) {
    ElMessage.error(err(e))
  }
}

async function doSell() {
  try {
    const body = { code: sellForm.code, day: sellForm.day, note: sellForm.note }
    if (sellForm.price !== null && sellForm.price !== '') body.price = Number(sellForm.price)
    const r = await api.post('/api/holdings/sell', body)
    ElMessage.success(r.msg)
    Object.assign(sellForm, { code: '', price: null, note: '' })
    await load(true)
  } catch (e) {
    ElMessage.error(err(e))
  }
}

async function runCheck() {
  try {
    await store.start('holdings_check', {}, '持仓检查')
  } catch (e) {
    ElMessage.error(err(e))
  }
}

function levelType(lv) {
  if (lv === null || lv === undefined || lv === '') return 'info'
  const n = Number(lv)
  if (Number.isFinite(n)) {
    if (n >= 3) return 'danger'
    if (n >= 1) return 'warning'
    return 'success'
  }
  const s = String(lv)
  if (s.includes('离场') || s.includes('止损') || s === 'C') return 'danger'
  if (s.includes('注意') || s.includes('警示') || s === 'B') return 'warning'
  return 'success'
}

function formatLedgerCell(val) {
  if (val == null || val === '') return '-'
  if (typeof val === 'object') {
    if (Array.isArray(val)) return val.join(', ')
    const keys = Object.keys(val)
    if (!keys.length) return '-'
    const parts = []
    for (const k of ['stop', 'target', 'be_trigger', 'be_price']) {
      if (val[k] != null) parts.push(`${k}:${val[k]}`)
    }
    return parts.length ? parts.join(' / ') : JSON.stringify(val)
  }
  return String(val)
}

function fillSell(code) {
  sellForm.code = code
  sellForm.day = today()
}

let handled = ''
watch(() => [store.current?.id, store.current?.state], async ([id, state]) => {
  if (!id || !state || id === handled || store.current?.job !== 'holdings_check') return
  if (!['done', 'error', 'cancelled'].includes(state)) return
  handled = id
  if (state === 'done') ElMessage.success('持仓检查完成')
  else if (state === 'error') ElMessage.error(store.current.error || '见日志')
  await load(true)
})

onMounted(() => load(true))
</script>

<template>
  <div class="page">
    <div class="card row">
      <span class="dim">台账 data/holdings/holdings.json · 按策略2 规则用收盘价判定离场</span>
      <span class="grow"></span>
      <el-button size="small" @click="load(true)">刷新</el-button>
      <el-button type="primary" size="small" :disabled="store.running" @click="runCheck">
        <el-icon><Refresh /></el-icon> 持仓检查（任务）
      </el-button>
    </div>

    <div class="card">
      <div class="section-title">持仓判定 <span class="extra">{{ checks.length }} 只</span></div>
      <el-table :data="checks" size="small" v-loading="loading" max-height="360" empty-text="当前无持仓">
        <el-table-column prop="code" label="代码" width="78" class-name="mono" />
        <el-table-column prop="name" label="名称" min-width="110" show-overflow-tooltip />
        <el-table-column label="现价" width="78" align="right">
          <template #default="{ row }">{{ fmtNum(row.price) }}</template>
        </el-table-column>
        <el-table-column label="买入价" width="78" align="right">
          <template #default="{ row }">{{ fmtNum(row.buy_price) }}<div class="dim" style="font-size: 11px">{{ row.buy_date }}</div></template>
        </el-table-column>
        <el-table-column label="份额" width="80" align="right">
          <template #default="{ row }">{{ row.shares }}</template>
        </el-table-column>
        <el-table-column label="持有天" width="70" align="right" prop="hold_days" />
        <el-table-column label="盈亏" width="100" align="right">
          <template #default="{ row }">
            <span :class="row.pnl_pct >= 0 ? 'up' : 'down'">{{ fmtPct(row.pnl_pct) }}</span>
            <div class="dim" style="font-size: 11px">{{ fmtNum(row.pnl_amount, 0) }}</div>
          </template>
        </el-table-column>
        <el-table-column label="止损 / 目标" width="130" align="right">
          <template #default="{ row }">
            <span class="down">{{ fmtNum(row.eff_stop ?? row.stop) }}</span> /
            <span class="up">{{ fmtNum(row.target) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="离场判定" width="120">
          <template #default="{ row }">
            <el-tag size="small" :type="row.error ? 'danger' : levelType(row.level)" effect="dark">{{ row.verdict || (row.error ? '数据异常' : '-') }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="信号" min-width="200" show-overflow-tooltip>
          <template #default="{ row }">{{ (row.signals || []).map((s) => Array.isArray(s) ? s[0] : s).join(' / ') }}</template>
        </el-table-column>
        <el-table-column label="操作" width="70">
          <template #default="{ row }"><el-button size="small" text type="primary" @click="fillSell(row.code)">卖出</el-button></template>
        </el-table-column>
      </el-table>
    </div>

    <div class="row" style="align-items: flex-start">
      <div class="card" style="flex: 1">
        <div class="section-title">登记买入</div>
        <el-form label-width="70px" size="small">
          <el-form-item label="代码"><el-input v-model="buyForm.code" placeholder="如 512670" /></el-form-item>
          <el-form-item label="名称"><el-input v-model="buyForm.name" placeholder="可空，自动按文件名" /></el-form-item>
          <el-form-item label="价格"><el-input-number v-model="buyForm.price" :min="0.001" :step="0.001" :precision="3" controls-position="right" style="width: 100%" /></el-form-item>
          <el-form-item label="份额"><el-input-number v-model="buyForm.shares" :min="100" :step="100" :precision="0" controls-position="right" style="width: 100%" /></el-form-item>
          <el-form-item label="日期"><el-date-picker v-model="buyForm.day" type="date" value-format="YYYY-MM-DD" style="width: 100%" /></el-form-item>
          <el-form-item label="备注"><el-input v-model="buyForm.note" /></el-form-item>
          <el-button type="primary" @click="doBuy">登记买入</el-button>
        </el-form>
      </div>
      <div class="card" style="flex: 1">
        <div class="section-title">登记卖出</div>
        <el-form label-width="70px" size="small">
          <el-form-item label="代码"><el-input v-model="sellForm.code" placeholder="如 512670" /></el-form-item>
          <el-form-item label="价格"><el-input-number v-model="sellForm.price" :min="0" :step="0.001" :precision="3" controls-position="right" style="width: 100%" placeholder="留空按当日收盘" /></el-form-item>
          <el-form-item label="日期"><el-date-picker v-model="sellForm.day" type="date" value-format="YYYY-MM-DD" style="width: 100%" /></el-form-item>
          <el-form-item label="备注"><el-input v-model="sellForm.note" /></el-form-item>
          <el-button type="danger" plain @click="doSell">登记卖出</el-button>
        </el-form>
      </div>
      <div class="card" style="flex: 1.2">
        <div class="section-title">原始台账 <span class="extra">holdings.json</span></div>
        <el-table :data="holdingRows" size="small" max-height="260" empty-text="空">
          <el-table-column prop="code" label="代码" width="80" class-name="mono" />
          <el-table-column v-for="k in holdingKeys" :key="k" :label="k" min-width="110" show-overflow-tooltip>
            <template #default="{ row }">{{ formatLedgerCell(row[k]) }}</template>
          </el-table-column>
        </el-table>
        <div class="section-title" style="margin-top: 12px">已平仓 <span class="extra">closed.json · {{ Object.keys(data.closed || {}).length }} 条</span></div>
        <pre class="mono dim" style="font-size: 11px; max-height: 120px; overflow: auto">{{ JSON.stringify(data.closed, null, 1) }}</pre>
      </div>
    </div>
  </div>
</template>
