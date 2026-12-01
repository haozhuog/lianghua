<script setup>
import { ref, watch, nextTick } from 'vue'
import { useApp } from '../store'
import { ElMessage } from 'element-plus'

const store = useApp()
const box = ref(null)
watch(() => store.logs.length, async () => {
  await nextTick()
  if (box.value) box.value.scrollTop = box.value.scrollHeight
})
async function copy() {
  await navigator.clipboard.writeText(store.logs.join('\n'))
  ElMessage.success('已复制')
}
</script>

<template>
  <el-drawer v-model="store.logOpen" direction="btr" size="46%" :with-header="true" title="任务日志（实时）">
    <div class="toolbar">
      <span class="dim mono">{{ store.logs.length }} 行</span>
      <el-button size="small" @click="copy">复制全部</el-button>
      <el-button size="small" @click="store.logs = []">清空显示</el-button>
    </div>
    <div ref="box" class="logbox mono">
      <div v-if="!store.logs.length" class="dim">暂无日志。运行抓数据 / 策略 / 持仓检查等任务时，这里会实时滚动输出。</div>
      <div v-for="(l, i) in store.logs" :key="i" class="line" :class="{ warn: l.includes('警告') || l.includes('❌'), ok: l.includes('✅') }">{{ l }}</div>
    </div>
  </el-drawer>
</template>

<style scoped>
.toolbar { display: flex; gap: 8px; align-items: center; margin-bottom: 8px; }
.logbox { height: calc(100% - 40px); overflow: auto; background: var(--output-bg); border: 1px solid var(--border); border-radius: 4px; padding: 8px 10px; font-size: 12px; line-height: 1.6; white-space: pre-wrap; word-break: break-all; }
.line.warn { color: #d9a35a; }
.line.ok { color: var(--green); }
</style>
