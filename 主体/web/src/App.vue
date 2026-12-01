<script setup>
import { onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { useApp } from './store'
import TaskChip from './components/TaskChip.vue'
import LogDrawer from './components/LogDrawer.vue'

const store = useApp()
const route = useRoute()
const menus = [
  { path: '/data', title: '数据', icon: 'Coin' },
  { path: '/strategy', title: '策略', icon: 'TrendCharts' },
  { path: '/holdings', title: '持仓', icon: 'Wallet' },
  { path: '/forward', title: '前向', icon: 'Timer' },
  { path: '/watch', title: '盯盘', icon: 'Monitor' },
  { path: '/backup', title: '备份', icon: 'FolderChecked' },
  { path: '/scheduler', title: '计划任务', icon: 'AlarmClock' },
  { path: '/settings', title: '设置', icon: 'Setting' },
]
onMounted(() => store.init())
</script>

<template>
  <div class="layout">
    <aside class="sider">
      <div class="brand">
        <span class="brand-dot"></span>
        量化面板
      </div>
      <router-link v-for="m in menus" :key="m.path" :to="m.path" class="menu-item"
                   :class="{ active: route.path === m.path }">
        <el-icon><component :is="m.icon" /></el-icon>
        <span>{{ m.title }}</span>
      </router-link>
      <div class="sider-foot">
        <div>v{{ store.version || 'dev' }}</div>
        <div class="dim">本地运行 · 127.0.0.1</div>
      </div>
    </aside>
    <div class="main">
      <header class="topbar">
        <div class="page-title">{{ route.meta.title }}</div>
        <div class="grow"></div>
        <TaskChip />
        <el-button size="small" text :bg="true" @click="store.logOpen = true">
          <el-icon><Document /></el-icon>
          <span style="margin-left: 4px">日志</span>
          <el-badge v-if="store.logs.length" :value="store.logs.length" :max="999" class="log-badge" />
        </el-button>
      </header>
      <main class="content">
        <router-view />
      </main>
    </div>
    <LogDrawer />
  </div>
</template>

<style scoped>
.layout { display: flex; height: 100%; }
.sider {
  width: 168px; flex: none; background: var(--menu-bg); border-right: 1px solid var(--border);
  display: flex; flex-direction: column; padding: 10px 8px;
}
.brand { font-size: 16px; font-weight: 700; padding: 8px 10px 14px; letter-spacing: 1px; display: flex; align-items: center; gap: 8px; }
.brand-dot { width: 10px; height: 10px; border-radius: 50%; background: var(--blue); box-shadow: 0 0 10px var(--blue); }
.menu-item {
  display: flex; align-items: center; gap: 10px; padding: 9px 12px; border-radius: 6px;
  color: var(--text-dim); text-decoration: none; margin-bottom: 2px;
}
.menu-item:hover { background: var(--panel); color: var(--text); }
.menu-item.active { background: var(--panel2); color: var(--text); }
.menu-item.active .el-icon { color: var(--blue); }
.sider-foot { margin-top: auto; padding: 10px 12px; font-size: 11px; color: var(--text-dim); line-height: 1.6; }
.main { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.topbar {
  height: 50px; flex: none; background: var(--bg-top); border-bottom: 1px solid var(--border);
  display: flex; align-items: center; gap: 12px; padding: 0 16px;
}
.page-title { font-weight: 600; font-size: 15px; }
.content { flex: 1; min-height: 0; overflow: auto; padding: 14px 16px; }
.log-badge { margin-left: 6px; }
.log-badge :deep(.el-badge__content) { position: static; transform: none; }
</style>
