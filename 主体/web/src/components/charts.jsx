import { useEffect, useRef } from 'react'
import * as echarts from 'echarts/core'
import { CandlestickChart, LineChart, BarChart, GaugeChart } from 'echarts/charts'
import {
  GridComponent,
  TooltipComponent,
  MarkLineComponent,
  DataZoomComponent,
  AxisPointerComponent,
  LegendComponent,
} from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { cssVar, useThemeVersion } from '@/lib/theme'

echarts.use([
  CandlestickChart,
  LineChart,
  BarChart,
  GaugeChart,
  GridComponent,
  TooltipComponent,
  MarkLineComponent,
  DataZoomComponent,
  AxisPointerComponent,
  LegendComponent,
  CanvasRenderer,
])

function useChart(elRef, build, deps) {
  const chartRef = useRef(null)
  useEffect(() => {
    if (!elRef.current) return undefined
    const chart = echarts.init(elRef.current)
    chartRef.current = chart
    const ro = new ResizeObserver(() => chart.resize())
    ro.observe(elRef.current)
    return () => {
      ro.disconnect()
      chart.dispose()
      chartRef.current = null
    }
  }, [elRef])
  useEffect(() => {
    const chart = chartRef.current
    if (!chart) return
    const option = build()
    if (!option) {
      chart.clear()
      return
    }
    chart.setOption(option, true)
  }, deps)
}

function tone() {
  return {
    up: cssVar('--up', '#be3136'),
    down: cssVar('--down', '#157847'),
    info: cssVar('--info', '#1e4b85'),
    warn: cssVar('--warn', '#945a0c'),
    ma5: cssVar('--chart-2', '#945a0c'),
    ma20: cssVar('--chart-4', '#6a569c'),
    accentTint: cssVar('--accent-tint', '#e4ecf5'),
    text: cssVar('--foreground', '#1b232e'),
    dim: cssVar('--muted-foreground', '#5d6774'),
    border: cssVar('--border', 'rgba(27,35,46,0.1)'),
    card: cssVar('--popover', '#ffffff'),
    grid: cssVar('--grid', 'rgba(27,35,46,0.07)'),
  }
}

function tip(t) {
  return {
    backgroundColor: t.card,
    borderColor: t.border,
    textStyle: { color: t.text, fontSize: 12 },
  }
}

const f3 = (v) => (v == null ? '-' : Number(v).toFixed(3))

export function KLineChart({ k, height = 440, viewDays = 120 }) {
  const el = useRef(null)
  const themeV = useThemeVersion()
  useChart(
    el,
    () => {
      if (!k || !k.dates || !k.dates.length) return null
      const t = tone()
      const plan = k.plan || {}
      const mkLabel = (text, color, position) => ({
        formatter: text,
        color,
        position,
        fontSize: 10,
        backgroundColor: t.card,
        padding: [1, 4],
        borderRadius: 3,
      })
      const marks = []
      if (plan.stop_loss != null)
        marks.push({ yAxis: plan.stop_loss, lineStyle: { color: t.down, width: 1 }, label: mkLabel(`止损 ${f3(plan.stop_loss)}`, t.down, 'insideEndBottom') })
      if (plan.eff_stop != null && plan.eff_stop !== plan.stop_loss)
        marks.push({ yAxis: plan.eff_stop, lineStyle: { color: t.warn, width: 1, type: 'dashed' }, label: mkLabel(`有效止损 ${f3(plan.eff_stop)}`, t.warn, 'insideStartBottom') })
      if (plan.be_trigger != null)
        marks.push({ yAxis: plan.be_trigger, lineStyle: { color: t.warn, width: 1, type: 'dotted' }, label: mkLabel(`保本 ${f3(plan.be_trigger)}`, t.warn, 'insideEndTop') })
      if (plan.target_price != null)
        marks.push({ yAxis: plan.target_price, lineStyle: { color: t.up, width: 1 }, label: mkLabel(`目标 ${f3(plan.target_price)}`, t.up, 'insideEndTop') })
      if (plan.price != null)
        marks.push({ yAxis: plan.price, lineStyle: { color: t.info, width: 1, type: 'dashed' }, label: mkLabel(`${plan.buy_label || '买点'} ${f3(plan.price)}`, t.info, 'insideStartTop') })
      const candles = k.dates.map((_, i) => [k.open[i], k.close[i], k.low[i], k.high[i]])
      const span = Math.min(viewDays || 120, k.dates.length)
      const start = Math.max(0, 100 - Math.round((span / k.dates.length) * 100))
      return {
        animation: false,
        tooltip: {
          trigger: 'axis',
          axisPointer: { type: 'cross' },
          ...tip(t),
          formatter: (params) => {
            const i = params[0].dataIndex
            const prev = i > 0 ? k.close[i - 1] : null
            const chg = prev ? ((k.close[i] - prev) / prev) * 100 : null
            const chgStr = chg == null ? '' : ` <span style="color:${chg >= 0 ? t.up : t.down}">${chg >= 0 ? '+' : ''}${chg.toFixed(2)}%</span>`
            let s = `<b>${k.name || ''} ${k.dates[i]}</b>${chgStr}<br/>`
            s += `开 ${f3(k.open[i])} 高 ${f3(k.high[i])} 低 ${f3(k.low[i])} 收 <b>${f3(k.close[i])}</b><br/>`
            if (k.raw_close && k.raw_close[i] != null) s += `裸价 ${f3(k.raw_close[i])}  `
            s += `量 ${k.volume[i] == null ? '-' : (k.volume[i] / 1e4).toFixed(0) + '万'}<br/>`
            s += `MA5 ${f3(k.ma5[i])} MA10 ${f3(k.ma10[i])} MA20 ${f3(k.ma20[i])}`
            return s
          },
        },
        legend: { data: ['K', 'MA5', 'MA10', 'MA20'], textStyle: { color: t.dim }, top: 0, itemWidth: 14 },
        grid: [
          { left: 56, right: 16, top: 30, height: '49%' },
          { left: 56, right: 16, top: '67%', height: '12%' },
        ],
        xAxis: [
          {
            type: 'category',
            data: k.dates,
            gridIndex: 0,
            boundaryGap: true,
            axisLine: { lineStyle: { color: t.border } },
            axisLabel: { show: false },
          },
          {
            type: 'category',
            data: k.dates,
            gridIndex: 1,
            axisLabel: { color: t.dim, fontSize: 10 },
            axisLine: { lineStyle: { color: t.border } },
          },
        ],
        yAxis: [
          { scale: true, gridIndex: 0, splitLine: { lineStyle: { color: t.grid } }, axisLabel: { color: t.dim } },
          { gridIndex: 1, axisLabel: { show: false }, splitLine: { show: false } },
        ],
        dataZoom: [
          { type: 'inside', xAxisIndex: [0, 1], start, end: 100 },
          {
            type: 'slider',
            xAxisIndex: [0, 1],
            bottom: 6,
            height: 14,
            start,
            end: 100,
            borderColor: t.border,
            fillerColor: t.accentTint,
            textStyle: { color: t.dim },
          },
        ],
        series: [
          {
            name: 'K',
            type: 'candlestick',
            data: candles,
            itemStyle: { color: t.up, color0: t.down, borderColor: t.up, borderColor0: t.down },
            markLine: marks.length ? { symbol: 'none', silent: true, animation: false, data: marks } : undefined,
          },
          { name: 'MA5', type: 'line', data: k.ma5, showSymbol: false, itemStyle: { color: t.ma5 }, lineStyle: { width: 1.2, color: t.ma5 } },
          { name: 'MA10', type: 'line', data: k.ma10, showSymbol: false, itemStyle: { color: t.info }, lineStyle: { width: 1.2, color: t.info } },
          { name: 'MA20', type: 'line', data: k.ma20, showSymbol: false, itemStyle: { color: t.ma20 }, lineStyle: { width: 1.2, color: t.ma20 } },
          {
            name: '成交量',
            type: 'bar',
            xAxisIndex: 1,
            yAxisIndex: 1,
            data: k.volume,
            itemStyle: { color: (p) => (k.close[p.dataIndex] >= k.open[p.dataIndex] ? t.up : t.down) },
          },
        ],
      }
    },
    [k, themeV, viewDays],
  )
  return <div ref={el} style={{ height }} className="w-full" />
}

export function IntradayChart({ bars = [], stop, target, prevClose, buyPrice, height = 260 }) {
  const el = useRef(null)
  const themeV = useThemeVersion()
  useChart(
    el,
    () => {
      if (!bars.length) return null
      const t = tone()
      const marks = []
      const add = (v, name, color, dash) => {
        if (v != null && v !== '' && !Number.isNaN(Number(v))) {
          marks.push({
            yAxis: Number(v),
            lineStyle: { color, width: 1, type: dash ? 'dashed' : 'solid' },
            label: { formatter: `${name} ${v}`, color, position: 'insideEndTop', fontSize: 11 },
          })
        }
      }
      add(prevClose, '昨收', t.dim, true)
      add(buyPrice, '买入', t.info, true)
      add(stop, '止损', t.down)
      add(target, '目标', t.up)
      return {
        animation: false,
        tooltip: { trigger: 'axis', ...tip(t) },
        legend: { data: ['价格', '成交量'], textStyle: { color: t.dim }, top: 0 },
        grid: [
          { left: 56, right: 16, top: 26, height: '52%' },
          { left: 56, right: 16, top: '68%', height: '16%' },
        ],
        xAxis: [
          {
            type: 'category',
            data: bars.map((b) => b.t),
            gridIndex: 0,
            axisLabel: { show: false },
            axisLine: { lineStyle: { color: t.border } },
          },
          {
            type: 'category',
            data: bars.map((b) => b.t),
            gridIndex: 1,
            axisLabel: { color: t.dim, fontSize: 10, interval: 7 },
            axisLine: { lineStyle: { color: t.border } },
          },
        ],
        yAxis: [
          { scale: true, gridIndex: 0, splitLine: { lineStyle: { color: t.grid } }, axisLabel: { color: t.dim } },
          { gridIndex: 1, axisLabel: { show: false }, splitLine: { show: false } },
        ],
        series: [
          {
            name: '价格',
            type: 'line',
            data: bars.map((b) => b.c),
            showSymbol: false,
            itemStyle: { color: t.info },
            lineStyle: { width: 1.5, color: t.info },
            areaStyle: { color: t.info, opacity: 0.08 },
            markLine: marks.length ? { symbol: 'none', silent: true, animation: false, data: marks } : undefined,
          },
          {
            name: '成交量',
            type: 'bar',
            xAxisIndex: 1,
            yAxisIndex: 1,
            data: bars.map((b) => b.v),
            itemStyle: {
              color: (p) => (p.dataIndex > 0 && bars[p.dataIndex].c >= bars[p.dataIndex - 1].c ? t.up : t.down),
            },
          },
        ],
      }
    },
    [bars, stop, target, prevClose, buyPrice, themeV],
  )
  return <div ref={el} style={{ height }} className="w-full" />
}

export function Gauge({ value = 0, title = '', max = 100, height = 150 }) {
  const el = useRef(null)
  const themeV = useThemeVersion()
  useChart(
    el,
    () => {
      const t = tone()
      const v = Number(value) || 0
      const color = v >= 60 ? t.up : v >= 40 ? t.warn : t.down
      return {
        animation: false,
        series: [
          {
            type: 'gauge',
            startAngle: 210,
            endAngle: -30,
            min: 0,
            max,
            splitNumber: 5,
            radius: '92%',
            center: ['50%', '55%'],
            progress: { show: true, width: 10, itemStyle: { color } },
            axisLine: { lineStyle: { width: 10, color: [[1, cssVar('--muted', '#ebe7de')]] } },
            axisTick: { show: false },
            splitLine: { length: 5, distance: -12, lineStyle: { color: t.border } },
            axisLabel: { show: false },
            pointer: { length: '55%', width: 4, itemStyle: { color } },
            anchor: { show: true, size: 7, itemStyle: { color } },
            title: { offsetCenter: [0, '30%'], color: t.dim, fontSize: 11 },
            detail: { valueAnimation: false, offsetCenter: [0, '62%'], fontSize: 22, fontWeight: 600, color: t.text, formatter: (x) => Math.round(x) },
            data: [{ value: v, name: title }],
          },
        ],
      }
    },
    [value, title, max, themeV],
  )
  return <div ref={el} style={{ height }} className="w-full" />
}
