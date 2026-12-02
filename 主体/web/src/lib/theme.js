import { useEffect, useState } from 'react'

// 主题切换后让 ECharts 重新取色
export function useThemeVersion() {
  const [v, setV] = useState(0)
  useEffect(() => {
    const ob = new MutationObserver(() => setV((x) => x + 1))
    ob.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
    return () => ob.disconnect()
  }, [])
  return v
}

export function cssVar(name, fallback = '') {
  if (typeof window === 'undefined') return fallback
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
  return v || fallback
}
