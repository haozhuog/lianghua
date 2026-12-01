<script setup>
import { computed } from 'vue'
import { fmtNum, oddsLabel } from '../api'

const props = defineProps({
  items: { type: Array, default: () => [] },
  kind: { type: String, default: 'rec' },
  selected: { type: String, default: '' },
  height: { type: [Number, String], default: 260 },
})
const emit = defineEmits(['select'])
const rows = computed(() => props.items || [])
function levelType(lv) {
  if (!lv) return 'info'
  if (String(lv).includes('A') || String(lv).includes('高')) return 'success'
  if (String(lv).includes('C') || String(lv).includes('低')) return 'danger'
  return 'warning'
}
</script>

<template>
  <el-table :data="rows" size="small" :height="height" highlight-current-row
            :row-class-name="({ row }) => (row.code === selected ? 'sel-row' : '')"
            @row-click="(row) => emit('select', row)" class="pool">
    <el-table-column prop="code" label="代码" width="68" class-name="mono" />
    <el-table-column prop="name" label="名称" min-width="90" show-overflow-tooltip />
    <el-table-column label="买分" width="48" align="right">
      <template #default="{ row }">{{ row.buy_score == null ? '-' : row.buy_score }}</template>
    </el-table-column>
    <el-table-column label="现价" width="62" align="right" class-name="mono">
      <template #default="{ row }">{{ fmtNum(row.price) }}</template>
    </el-table-column>
    <el-table-column label="止损" width="62" align="right" class-name="mono">
      <template #default="{ row }"><span class="down">{{ fmtNum(row.stop_loss) }}</span></template>
    </el-table-column>
    <el-table-column label="目标" width="62" align="right" class-name="mono">
      <template #default="{ row }"><span class="up">{{ fmtNum(row.target_price) }}</span></template>
    </el-table-column>
    <el-table-column label="赔率" width="48" align="right">
      <template #default="{ row }">
        <span :title="oddsLabel(row.odds_basis)">{{ row.odds == null ? '-' : Number(row.odds).toFixed(2) }}</span>
      </template>
    </el-table-column>
    <template v-if="kind === 'rec'">
      <el-table-column label="评分" width="48" align="right">
        <template #default="{ row }">{{ row.score == null ? '-' : Math.round(row.score) }}</template>
      </el-table-column>
      <el-table-column label="等级" width="58">
        <template #default="{ row }">
          <el-tag v-if="row.level" size="small" :type="levelType(row.level)" effect="plain">{{ row.level }}</el-tag>
          <span v-else>-</span>
        </template>
      </el-table-column>
    </template>
  </el-table>
</template>

<style>
.pool .sel-row { background: rgba(61, 120, 168, 0.22) !important; }
.pool .el-table__row { cursor: pointer; }
</style>
