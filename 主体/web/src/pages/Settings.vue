<script setup>
import { ref, reactive, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import { api, err } from '../api'

const info = ref(null)
const loading = ref(false)
const form = reactive({ capital: null, daily_time: '', port: null, theme: 'dark', pushplus_token: '' })
const selftest = ref(null)
const netCheck = ref(false)
const testing = ref(false)

function fill(s) {
  info.value = s
  Object.assign(form, {
    capital: s.capital, daily_time: s.daily_time, port: s.port, theme: s.theme || 'dark', pushplus_token: '',
  })
}

async function load() {
  try {
    fill(await api.get('/api/settings'))
  } catch (e) {
    ElMessage.error(err(e))
  }
}

async function save() {
  const patch = {
    capital: Number(form.capital),
    daily_time: form.daily_time,
    port: Number(form.port),
    theme: form.theme,
  }
  if (form.pushplus_token !== '') patch.pushplus_token = form.pushplus_token
  try {
    const s = await api.put('/api/settings', patch)
    fill(s)
    document.documentElement.classList.toggle('dark', s.theme !== 'light')
    document.documentElement.classList.toggle('light', s.theme === 'light')
    ElMessage.success('已保存（端口在下次启动时生效）')
  } catch (e) {
    ElMessage.error(err(e))
  }
}

async function clearToken() {
  try {
    const s = await api.put('/api/settings', { pushplus_token: '' })
    fill(s)
    ElMessage.success('已清除 token')
  } catch (e) {
    ElMessage.error(err(e))
  }
}

async function openFolder(target) {
  try {
    const r = await api.post('/api/settings/open-folder', { target })
    ElMessage.success(`已打开 ${r.path}`)
  } catch (e) {
    ElMessage.error(err(e))
  }
}

async function runSelftest() {
  testing.value = true
  try {
    selftest.value = await api.get(`/api/selftest?net=${netCheck.value ? '1' : '0'}`)
  } catch (e) {
    ElMessage.error(err(e))
  } finally {
    testing.value = false
  }
}

const tone = (ok) => (ok ? 'success' : 'danger')
const text = (ok) => (ok ? '通过' : '失败')

onMounted(async () => {
  await load()
  await runSelftest()
})
</script>

<template>
  <div class="page" v-loading="loading">
    <div class="row" style="align-items: flex-start">
      <div class="card" style="flex: 1; min-width: 360px">
        <div class="section-title">参数 <span class="extra">保存到 config/app_config.json</span></div>
        <el-form label-width="110px" size="small" v-if="info">
          <el-form-item label="单笔资金">
            <el-input-number v-model="form.capital" :min="100" :max="100000000" :step="100" controls-position="right" />
            <span class="dim" style="margin-left: 8px">元 · 策略2 买入份额按此计算</span>
          </el-form-item>
          <el-form-item label="每日运行时间">
            <el-input v-model="form.daily_time" placeholder="HH:MM" style="width: 120px" class="mono" />
            <span class="dim" style="margin-left: 8px">同步到计划任务页</span>
          </el-form-item>
          <el-form-item label="端口">
            <el-input-number v-model="form.port" :min="1024" :max="65535" :step="1" controls-position="right" />
            <span class="dim" style="margin-left: 8px">占用时自动顺延</span>
          </el-form-item>
          <el-form-item label="主题">
            <el-radio-group v-model="form.theme">
              <el-radio-button value="dark">暗色</el-radio-button>
              <el-radio-button value="light">浅色</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <el-form-item label="PushPlus Token">
            <el-input v-model="form.pushplus_token" type="password" show-password
                      :disabled="info.pushplus_from_env || info.pushplus_from_quant_secret"
                      :placeholder="info.pushplus_configured ? `已配置 ${info.pushplus_masked}（留空不改）` : '未配置，填写后保存'" />
            <span v-if="info.pushplus_from_env" class="dim" style="margin-left: 8px">来自环境变量 PUSHPLUS_TOKEN（只读）</span>
            <span v-else-if="info.pushplus_from_quant_secret" class="dim" style="margin-left: 8px">来自环境变量 QUANT_SECRET 指定文件（只读）</span>
            <el-button v-else-if="info.pushplus_configured" size="small" text type="danger" style="margin-left: 8px" @click="clearToken">清除</el-button>
          </el-form-item>
          <el-form-item>
            <el-button type="primary" @click="save">保存</el-button>
            <span class="dim" style="margin-left: 8px">token 写入 config/secret.json（不随包分发）</span>
          </el-form-item>
        </el-form>
      </div>

      <div class="card" style="flex: 1; min-width: 360px">
        <div class="section-title">目录</div>
        <el-descriptions :column="1" size="small" border v-if="info">
          <el-descriptions-item label="程序目录"><span class="mono" style="font-size: 12px">{{ info.home }}</span></el-descriptions-item>
          <el-descriptions-item label="数据目录">
            <span class="mono" style="font-size: 12px">{{ info.data_dir }}</span>
            <el-button size="small" text type="primary" style="margin-left: 6px" @click="openFolder('data')">打开</el-button>
          </el-descriptions-item>
          <el-descriptions-item label="ETF 目录">
            <span class="mono" style="font-size: 12px">{{ info.etf_dir }}</span>
            <el-button size="small" text type="primary" style="margin-left: 6px" @click="openFolder('etf')">打开</el-button>
          </el-descriptions-item>
          <el-descriptions-item label="备份目录">
            <span class="mono" style="font-size: 12px">{{ info.backup_dir }}</span>
            <el-button size="small" text type="primary" style="margin-left: 6px" @click="openFolder('backup')">打开</el-button>
          </el-descriptions-item>
          <el-descriptions-item label="配置文件">
            <span class="mono" style="font-size: 12px">{{ info.config_file }}</span>
            <el-button size="small" text type="primary" style="margin-left: 6px" @click="openFolder('config')">打开</el-button>
          </el-descriptions-item>
          <el-descriptions-item label="密钥文件"><span class="mono" style="font-size: 12px">{{ info.secret_file }}</span></el-descriptions-item>
        </el-descriptions>
        <div class="section-title" style="margin-top: 12px">关于</div>
        <div class="dim" style="line-height: 1.8" v-if="info">
          版本 <b>{{ info.version }}</b> · {{ info.sha }} · {{ info.build_time }}<br />
          Python {{ info.python }} · PID {{ info.pid }} · {{ info.frozen ? '桌面版' : '开发态' }}<br />
          <span class="mono" style="font-size: 12px">{{ info.exe }}</span><br />
          静态页面：{{ info.static_ok ? '正常' : '缺失' }} <span class="mono" style="font-size: 12px">{{ info.static_dir }}</span>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="row" style="margin-bottom: 8px">
        <div class="section-title" style="margin: 0">自检</div>
        <span class="grow"></span>
        <el-checkbox v-model="netCheck">包含网络检查（动态 ETF 列表）</el-checkbox>
        <el-button size="small" :loading="testing" @click="runSelftest">重新自检</el-button>
      </div>
      <el-table v-if="selftest" :data="selftest.checks" size="small">
        <el-table-column label="结果" width="80">
          <template #default="{ row }"><el-tag size="small" :type="tone(row.ok)" effect="dark">{{ text(row.ok) }}</el-tag></template>
        </el-table-column>
        <el-table-column prop="name" label="检查项" width="200" />
        <el-table-column prop="detail" label="详情">
          <template #default="{ row }"><span class="mono" style="font-size: 12px">{{ row.detail }}</span></template>
        </el-table-column>
      </el-table>
    </div>
  </div>
</template>
