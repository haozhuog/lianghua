<script setup>
import { ref, computed, onMounted, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, err } from '../api'
import { useApp } from '../store'

const store = useApp()
const info = ref(null)
const time = ref('15:40')
const logOpen = ref(false)

const supported = computed(() => !!info.value?.supported)
const registered = computed(() => !!info.value?.registered)
const fieldRows = computed(() => Object.entries(info.value?.fields || {}).map(([k, v]) => ({ k, v })))
const fieldLabel = {
  status: '状态', next_run: '下次运行', last_run: '上次运行', last_result: '上次结果',
  task_to_run: '要运行的任务', schedule: '计划类型', start_time: '开始时间', days: '星期',
}

async function load() {
  try {
    info.value = await api.get('/api/scheduler')
    if (info.value?.daily_time) time.value = info.value.daily_time
  } catch (e) {
    ElMessage.error(err(e))
  }
}

async function save() {
  try {
    const r = await api.post('/api/scheduler', { time: time.value })
    ElMessage.success(r.message || '已注册')
    info.value = r.scheduler
  } catch (e) {
    ElMessage.error(err(e))
  }
}

async function remove() {
  try {
    await ElMessageBox.confirm(`删除计划任务 ${info.value?.name || 'QuantPanel-Daily'}？`, '删除', { type: 'warning' })
  } catch {
    return
  }
  try {
    const r = await api.del('/api/scheduler')
    ElMessage.success(r.message || '已删除')
    info.value = r.scheduler
  } catch (e) {
    ElMessage.error(err(e))
  }
}

async function runNow() {
  try {
    await store.start('daily', {}, '立即执行每日流程')
  } catch (e) {
    ElMessage.error(err(e))
  }
}

let handled = ''
watch(() => [store.current?.id, store.current?.state], async ([id, state]) => {
  if (!id || !state || id === handled || store.current?.job !== 'daily') return
  if (!['done', 'error', 'cancelled'].includes(state)) return
  handled = id
  if (state === 'done') ElMessage.success('每日流程完成')
  else if (state === 'error') ElMessage.error(store.current.error || '见日志')
  await load()
})

onMounted(load)
</script>

<template>
  <div class="page">
    <el-alert v-if="info && !supported" type="info" :closable="false" show-icon
              :title="info.hint?.note || '当前系统不支持计划任务自动注册，开发态可用下方「立即执行」测试每日流程。'" />
    <el-alert v-else-if="info && info.backend === 'cron' && !registered" type="info" :closable="false" show-icon
              title="Linux/macOS 使用 crontab 定时执行；点击「注册」可直接写入，也可复制下方命令手动安装。" />
    <el-alert v-else-if="info && info.stale" type="warning" :closable="false" show-icon
              title="程序文件夹被移动过，计划任务里的路径已失效，请重新注册。"
              :description="info.command" />

    <div class="kpi-row">
      <div class="kpi">
        <div class="label">任务状态</div>
        <div class="value">
          <el-tag v-if="!supported" type="info">不支持</el-tag>
          <el-tag v-else-if="registered" :type="info.stale ? 'warning' : 'success'" effect="dark">{{ info.stale ? '路径失效' : '已注册' }}</el-tag>
          <el-tag v-else type="info" effect="plain">未注册</el-tag>
        </div>
        <div class="sub">{{ info?.name || 'QuantPanel-Daily' }} · 每周一至周五 {{ time }}</div>
      </div>
      <div class="kpi">
        <div class="label">下次运行</div>
        <div class="value" style="font-size: 18px">{{ info?.fields?.next_run || '-' }}</div>
        <div class="sub">上次：{{ info?.fields?.last_run || '-' }} · 结果 {{ info?.fields?.last_result || '-' }}</div>
      </div>
      <div class="kpi">
        <div class="label">执行程序</div>
        <div class="value mono" style="font-size: 12px; word-break: break-all">{{ info?.exe || '-' }}</div>
        <div class="sub mono">{{ info?.command || `<exe> --job daily` }}</div>
      </div>
      <div class="kpi">
        <div class="label">最近日志</div>
        <div class="value" style="font-size: 14px">{{ info?.last_log?.name || '暂无' }}</div>
        <div class="sub">{{ info?.last_log ? `${info.last_log.lines} 行` : 'data/cache/daily_run_*.log' }}</div>
        <el-button v-if="info?.last_log" size="small" text type="primary" @click="logOpen = true">查看</el-button>
      </div>
    </div>

    <div class="card">
      <div class="section-title">注册 / 更新 <span class="extra">每日：抓数据 → 策略2 → 回填前向 → 持仓检查，失败推送告警</span></div>
      <div class="row">
        <span class="dim">每天时间</span>
        <el-input v-model="time" placeholder="HH:MM" style="width: 120px" class="mono" />
        <el-button type="primary" :disabled="!supported" @click="save">{{ registered ? '更新' : '注册' }}</el-button>
        <el-button type="danger" plain :disabled="!supported || !registered" @click="remove">删除任务</el-button>
        <el-button :disabled="store.running" @click="runNow">立即执行每日流程</el-button>
        <span class="grow"></span>
        <el-button size="small" @click="load">刷新</el-button>
      </div>
      <div class="dim" style="font-size: 12px; margin-top: 8px">
        {{ info?.hint?.note || '计划任务由系统定时调度在后台启动 <程序> --job daily，不弹窗口；若电脑在设定时间关机不会自动补跑，可手动点「立即执行」。' }}
      </div>
      <div v-if="info?.hint?.commands?.length && info?.backend === 'cron'" class="mono dim"
           style="font-size: 12px; margin-top: 8px; white-space: pre-wrap; word-break: break-all">{{ info.hint.commands.join('\n') }}</div>
    </div>

    <div class="card" v-if="supported && fieldRows.length">
      <div class="section-title">任务计划程序详情</div>
      <el-descriptions :column="2" size="small" border>
        <el-descriptions-item v-for="r in fieldRows" :key="r.k" :label="fieldLabel[r.k] || r.k">
          <span class="mono" style="font-size: 12px">{{ r.v }}</span>
        </el-descriptions-item>
      </el-descriptions>
    </div>

    <el-drawer v-model="logOpen" title="最近一次每日流程日志" size="50%" direction="btt">
      <pre class="mono" style="font-size: 12px; white-space: pre-wrap">{{ (info?.last_log?.tail || []).join('\n') }}</pre>
    </el-drawer>
  </div>
</template>
