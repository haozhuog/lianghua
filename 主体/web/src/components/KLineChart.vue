<script setup>
import { ref, watch, onMounted, onBeforeUnmount } from 'vue'
import * as echarts from 'echarts/core'
import { CandlestickChart, LineChart, BarChart } from 'echarts/charts'
import {
  GridComponent, TooltipComponent, MarkLineComponent, DataZoomComponent,
  AxisPointerComponent, LegendComponent,
} from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'

echarts.use([CandlestickChart, LineChart, BarChart, GridComponent, TooltipComponent,
  MarkLineComponent, DataZoomComponent, AxisPointerComponent, LegendComponent, CanvasRenderer])

const props = defineProps({
  k: { type: Object, default: null },
  height: { type: Number, default: 440 },
})
const el = ref(null)
let chart = null
let ro = null

function render() {
  if (!el.value) return
  if (!chart) chart = echarts.init(el.value)
  const k = props.k
  if (!k || !k.dates || !k.dates.length) {
    chart.clear()
    return
  }
  const plan = k.plan || {}
  const marks = []
  if (plan.stop_loss != null) {
    marks.push({ yAxis: plan.stop_loss, name: '止损', lineStyle: { color: '#4a9a6a', width: 1 }, label: { formatter: `止损 ${plan.stop_loss}`, color: '#4a9a6a', position: 'insideEndTop', fontSize: 11 } })
  }
  if (plan.target_price != null) {
    marks.push({ yAxis: plan.target_price, name: '目标', lineStyle: { color: '#a84a4a', width: 1 }, label: { formatter: `目标 ${plan.target_price}`, color: '#a84a4a', position: 'insideEndTop', fontSize: 11 } })
  }
  if (plan.price != null) {
    marks.push({ yAxis: plan.price, name: '买点', lineStyle: { color: '#3d78a8', width: 1, type: 'dashed' }, label: { formatter: `买点 ${plan.price}`, color: '#3d78a8', position: 'insideStartTop', fontSize: 11 } })
  }
  const candles = k.dates.map((_, i) => [k.open[i], k.close[i], k.low[i], k.high[i]])
  chart.setOption({
    animation: false,
    tooltip: {
      trigger: 'axis', axisPointer: { type: 'cross' },
      backgroundColor: '#1e242b', borderColor: '#2c343d', textStyle: { color: '#d0d6dd', fontSize: 12 },
      formatter: (params) => {
        const i = params[0].dataIndex
        const f = (v) => (v == null ? '-' : Number(v).toFixed(3))
        let s = `<b>${k.name || ''} ${k.dates[i]}</b><br/>`
        s += `开 ${f(k.open[i])} 高 ${f(k.high[i])} 低 ${f(k.low[i])} 收 <b>${f(k.close[i])}</b><br/>`
        if (k.raw_close && k.raw_close[i] != null) s += `裸价 ${f(k.raw_close[i])}  `
        s += `量 ${k.volume[i] == null ? '-' : (k.volume[i] / 1e4).toFixed(0) + '万'}<br/>`
        s += `MA5 ${f(k.ma5[i])} MA10 ${f(k.ma10[i])} MA20 ${f(k.ma20[i])}`
        return s
      },
    },
    legend: { data: ['K', 'MA5', 'MA10', 'MA20'], textStyle: { color: '#7a828c' }, top: 0, itemWidth: 14 },
    grid: [
      { left: 56, right: 16, top: 30, height: '56%' },
      { left: 56, right: 16, top: '72%', height: '14%' },
    ],
    xAxis: [
      { type: 'category', data: k.dates, gridIndex: 0, boundaryGap: true,
        axisLine: { lineStyle: { color: '#2c343d' } }, axisLabel: { color: '#7a828c' } },
      { type: 'category', data: k.dates, gridIndex: 1, axisLabel: { show: false },
        axisLine: { lineStyle: { color: '#2c343d' } } },
    ],
    yAxis: [
      { scale: true, gridIndex: 0, splitLine: { lineStyle: { color: '#20272f' } }, axisLabel: { color: '#7a828c' } },
      { gridIndex: 1, axisLabel: { show: false }, splitLine: { show: false } },
    ],
    dataZoom: [
      { type: 'inside', xAxisIndex: [0, 1], start: Math.max(0, 100 - Math.round(120 / k.dates.length * 100)), end: 100 },
      { type: 'slider', xAxisIndex: [0, 1], bottom: 2, height: 16, start: Math.max(0, 100 - Math.round(120 / k.dates.length * 100)), end: 100,
        borderColor: '#2c343d', fillerColor: 'rgba(61,120,168,0.18)', textStyle: { color: '#7a828c' } },
    ],
    series: [
      {
        name: 'K', type: 'candlestick', data: candles,
        itemStyle: { color: '#a84a4a', color0: '#4a9a6a', borderColor: '#a84a4a', borderColor0: '#4a9a6a' },
        markLine: marks.length ? { symbol: 'none', silent: true, animation: false, data: marks } : undefined,
      },
      { name: 'MA5', type: 'line', data: k.ma5, showSymbol: false, lineStyle: { width: 1, color: '#d9c96a' } },
      { name: 'MA10', type: 'line', data: k.ma10, showSymbol: false, lineStyle: { width: 1, color: '#3d78a8' } },
      { name: 'MA20', type: 'line', data: k.ma20, showSymbol: false, lineStyle: { width: 1, color: '#c08a3e' } },
      {
        name: '成交量', type: 'bar', xAxisIndex: 1, yAxisIndex: 1, data: k.volume,
        itemStyle: { color: (p) => (k.close[p.dataIndex] >= k.open[p.dataIndex] ? '#7a3a3a' : '#356a4f') },
      },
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
watch(() => props.k, render)
</script>

<template>
  <div ref="el" class="kline" :style="{ height: height + 'px' }"></div>
</template>

<style scoped>
.kline { width: 100%; }
</style>
