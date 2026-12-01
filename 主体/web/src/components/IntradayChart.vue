<script setup>
import { ref, watch, onMounted, onBeforeUnmount } from 'vue'
import * as echarts from 'echarts/core'
import { LineChart, BarChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, MarkLineComponent, AxisPointerComponent, LegendComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'

echarts.use([LineChart, BarChart, GridComponent, TooltipComponent, MarkLineComponent, AxisPointerComponent, LegendComponent, CanvasRenderer])

const props = defineProps({
  bars: { type: Array, default: () => [] },
  stop: { type: [Number, String], default: null },
  target: { type: [Number, String], default: null },
  prevClose: { type: [Number, String], default: null },
  height: { type: Number, default: 260 },
})
const el = ref(null)
let chart = null
let ro = null

function render() {
  if (!el.value) return
  if (!chart) chart = echarts.init(el.value)
  if (!props.bars.length) {
    chart.clear()
    return
  }
  const marks = []
  const add = (v, name, color, dash) => {
    if (v != null && v !== '' && !Number.isNaN(Number(v))) {
      marks.push({ yAxis: Number(v), lineStyle: { color, width: 1, type: dash ? 'dashed' : 'solid' },
        label: { formatter: `${name} ${v}`, color, position: 'insideEndTop', fontSize: 11 } })
    }
  }
  add(props.prevClose, '昨收', '#7a828c', true)
  add(props.stop, '止损', '#4a9a6a')
  add(props.target, '目标', '#a84a4a')
  chart.setOption({
    animation: false,
    tooltip: { trigger: 'axis', backgroundColor: '#1e242b', borderColor: '#2c343d', textStyle: { color: '#d0d6dd', fontSize: 12 } },
    legend: { data: ['价格', '成交量'], textStyle: { color: '#7a828c' }, top: 0 },
    grid: [{ left: 56, right: 16, top: 28, height: '62%' }, { left: 56, right: 16, top: '76%', height: '14%' }],
    xAxis: [
      { type: 'category', data: props.bars.map((b) => b.t), gridIndex: 0, axisLabel: { color: '#7a828c' }, axisLine: { lineStyle: { color: '#2c343d' } } },
      { type: 'category', data: props.bars.map((b) => b.t), gridIndex: 1, axisLabel: { show: false }, axisLine: { lineStyle: { color: '#2c343d' } } },
    ],
    yAxis: [
      { scale: true, gridIndex: 0, splitLine: { lineStyle: { color: '#20272f' } }, axisLabel: { color: '#7a828c' } },
      { gridIndex: 1, axisLabel: { show: false }, splitLine: { show: false } },
    ],
    series: [
      { name: '价格', type: 'line', data: props.bars.map((b) => b.c), showSymbol: false, smooth: false,
        lineStyle: { width: 1.5, color: '#3d78a8' }, areaStyle: { color: 'rgba(61,120,168,0.12)' },
        markLine: marks.length ? { symbol: 'none', silent: true, animation: false, data: marks } : undefined },
      { name: '成交量', type: 'bar', xAxisIndex: 1, yAxisIndex: 1, data: props.bars.map((b) => b.v),
        itemStyle: { color: (p) => (p.dataIndex > 0 && props.bars[p.dataIndex].c >= props.bars[p.dataIndex - 1].c ? '#7a3a3a' : '#356a4f') } },
    ],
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
watch(() => [props.bars, props.stop, props.target, props.prevClose], render)
</script>

<template>
  <div ref="el" :style="{ height: height + 'px' }"></div>
</template>
