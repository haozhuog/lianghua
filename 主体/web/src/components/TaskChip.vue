<script setup>
import { computed } from 'vue'
import { useApp } from '../store'

const store = useApp()
const t = computed(() => store.current)
const stateType = computed(() => {
  const s = t.value?.state
  return { queued: 'info', running: 'primary', done: 'success', error: 'danger', cancelled: 'info' }[s] || 'info'
})
const stateText = computed(() => {
  const s = t.value?.state
  return { queued: '排队', running: '运行中', done: '完成', error: '失败', cancelled: '已取消' }[s] || s
})
const progressText = computed(() => {
  const p = t.value?.progress
  if (!p) return ''
  if (p.n) return `${p.i}/${p.n}${p.code ? ' · ' + p.code : ''}`
  return ''
})
</script>

<template>
  <div v-if="t" class="chip" :class="t.state">
    <span class="label">{{ t.label || t.job }}</span>
    <el-tag size="small" :type="stateType" effect="dark" round>{{ stateText }}</el-tag>
    <template v-if="t.state === 'running' || t.state === 'queued'">
      <el-progress :percentage="store.pct" :stroke-width="8" :show-text="false" class="bar" />
      <span class="mono dim">{{ progressText }}</span>
      <el-button size="small" text type="danger" @click="store.cancel()">取消</el-button>
    </template>
    <el-button v-else size="small" text @click="store.logOpen = true">日志</el-button>
  </div>
</template>

<style scoped>
.chip { display: flex; align-items: center; gap: 10px; padding: 4px 10px; border: 1px solid var(--border); border-radius: 16px; background: var(--panel); }
.chip .label { font-size: 12px; }
.bar { width: 110px; }
</style>
