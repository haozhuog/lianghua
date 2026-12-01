import { createRouter, createWebHashHistory } from 'vue-router'

const routes = [
  { path: '/', redirect: '/data' },
  { path: '/data', component: () => import('./pages/Data.vue'), meta: { title: '数据' } },
  { path: '/strategy', component: () => import('./pages/Strategy.vue'), meta: { title: '策略' } },
  { path: '/holdings', component: () => import('./pages/Holdings.vue'), meta: { title: '持仓' } },
  { path: '/forward', component: () => import('./pages/Forward.vue'), meta: { title: '前向' } },
  { path: '/watch', component: () => import('./pages/Watch.vue'), meta: { title: '盯盘' } },
  { path: '/backup', component: () => import('./pages/Backup.vue'), meta: { title: '备份' } },
  { path: '/scheduler', component: () => import('./pages/Scheduler.vue'), meta: { title: '计划任务' } },
  { path: '/settings', component: () => import('./pages/Settings.vue'), meta: { title: '设置' } },
]

export default createRouter({
  history: createWebHashHistory(),
  routes,
})
