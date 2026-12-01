<script setup>
import { ref, watch, onMounted, onBeforeUnmount, computed } from 'vue'
import * as echarts from 'echarts/core'
import { GaugeChart } from 'echarts/charts'
import { CanvasRenderer } from 'echarts/renderers'

echarts.use([GaugeChart, CanvasRenderer])

const props = defineProps({
  value: { type: [Number, String], default: 0 },
  title: { type: String, default: '' },
  max: { type: Number, default: 100 },
  height: { type: Number, default: 150 },
})
const el = ref(null)
let chart = null
let ro = null
const color = computed(() => (props.value >= 60 ? '#a84a4a' : props.value >= 40 ? '#c08a3e' : '#4a9a6a'))

function render() {
  if (!el.value) return
  if (!chart) chart = echarts.init(el.value)
  chart.setOption({
    animation: false,
    series: [{
      type: 'gauge', startAngle: 210, endAngle: -30, min: 0, max: props.max,
      radius: '100%', center: ['50%', '60%'],
      progress: { show: true, width: 10, itemStyle: { color: color.value } },
      axisLine: { lineStyle: { width: 10, color: [[1, '#252c34']] } },
      axisTick: { show: false },
      splitLine: { length: 6, distance: -14, lineStyle: { color: '#3a444f' } },
      axisLabel: { color: '#7a828c', distance: 14, fontSize: 10 },
      pointer: { length: '58%', width: 4, itemStyle: { color: color.value } },
      anchor: { show: true, size: 8, itemStyle: { color: color.value } },
      title: { offsetCenter: [0, '32%'], color: '#7a828c', fontSize: 12 },
      detail: { valueAnimation: false, offsetCenter: [0, '62%'], fontSize: 22, color: '#d0d6dd', formatter: (v) => Math.round(v) },
      data: [{ value: Number(props.value) || 0, name: props.title }],
    }],
  }, true)
}
onMounted(() => {
  render()
  ro = new ResizeObserver(() => chart && chart.resize())
  ro.observe(el.value)
})
onBeforeUnmount(() => {
  ro && ro.disconnect()
  chart && chart.dispose()
  chart = null
})
watch(() => [props.value, props.title], render)
</script>

<template>
  <div ref="el" :style="{ height: height + 'px' }"></div>
</template>
