<script setup lang="ts">
// 平台通用（project-agnostic）：把任意工具返回的 rows（对象数组）渲染成可查看/排序/导出的结果表。
// biao 的 SQL 结果、yanchang 问数、jianyan 明细都走这同一套，组件内不含任何 project 专属分支。
import { computed, ref } from 'vue';

const props = defineProps<{ columns?: string[]; rows: any[] }>();

const PAGE = 50; // 默认只渲染前 50 行，避免大结果集压垮 DOM；可展开看全部（虚拟滚动另作 H2）
const PRIMITIVE_COL = '值';

const expanded = ref(false);
const sortKey = ref('');
const sortDir = ref<'asc' | 'desc'>('asc');

// rows 三种常见形态：SQL 位置元组[[..]] / 对象数组[{..}] / 标量数组[..]，都要能渲染
type RowShape = 'array' | 'object' | 'primitive';
const shape = computed<RowShape>(() => {
  const first = props.rows?.[0];
  if (Array.isArray(first)) return 'array'; // 后端 ask_data 现回位置元组
  if (first !== null && typeof first === 'object') return 'object';
  return 'primitive';
});

const displayCols = computed<string[]>(() => {
  const rows = props.rows;
  if (!Array.isArray(rows) || rows.length === 0) return [];
  if (shape.value === 'primitive') return [PRIMITIVE_COL];
  if (shape.value === 'array') {
    // 位置元组：优先用后端随 rows 下发的语义列名 props.columns，缺失/不足补「列N」
    let maxLen = 0;
    for (const r of rows) {
      if (Array.isArray(r)) maxLen = Math.max(maxLen, r.length);
    }
    return Array.from(
      { length: maxLen },
      (_, i) => props.columns?.[i] || `列${i + 1}`,
    );
  }
  // 对象数组：列 = 前若干行键的并集，容忍稀疏字段
  const keys = new Set<string>();
  for (const r of rows.slice(0, 20)) {
    if (r && typeof r === 'object' && !Array.isArray(r)) {
      Object.keys(r).forEach((k) => keys.add(k));
    }
  }
  return [...keys];
});

function valueAt(row: any, col: string, colIndex: number) {
  if (shape.value === 'primitive') return row;
  if (shape.value === 'array') return row?.[colIndex];
  return row?.[col];
}

function cell(row: any, col: string, colIndex: number) {
  const v = valueAt(row, col, colIndex);
  if (v === null || v === undefined) return '';
  return typeof v === 'object' ? JSON.stringify(v) : v;
}

const sortedRows = computed(() => {
  const rows = props.rows || [];
  if (!sortKey.value) return rows;
  const ci = displayCols.value.indexOf(sortKey.value);
  const dir = sortDir.value === 'asc' ? 1 : -1;
  return rows.toSorted((a, b) => {
    const va = valueAt(a, sortKey.value, ci);
    const vb = valueAt(b, sortKey.value, ci);
    const na = Number(va);
    const nb = Number(vb);
    // 两值皆可转数字 → 数值排序，否则按中文本地化字符串
    if (!Number.isNaN(na) && !Number.isNaN(nb) && va !== '' && vb !== '') {
      return (na - nb) * dir;
    }
    return String(va ?? '').localeCompare(String(vb ?? ''), 'zh') * dir;
  });
});

const shownRows = computed(() =>
  expanded.value ? sortedRows.value : sortedRows.value.slice(0, PAGE),
);

function toggleSort(col: string) {
  if (sortKey.value === col) {
    sortDir.value = sortDir.value === 'asc' ? 'desc' : 'asc';
  } else {
    sortKey.value = col;
    sortDir.value = 'asc';
  }
}

function exportCsv() {
  const cols = displayCols.value;
  const esc = (v: any) => {
    const s = v === null || v === undefined ? '' : String(v);
    return /[\n",]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s;
  };
  const header = cols.map((c) => esc(c)).join(',');
  const body = (props.rows || [])
    .map((r) => cols.map((c, i) => esc(cell(r, c, i))).join(','))
    .join('\n');
  const csv = `\uFEFF${header}\n${body}`; // 显式 BOM 转义：保 Excel 打开中文不乱码
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `tool-result-${props.rows.length}.csv`;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}
</script>

<template>
  <div v-if="rows && rows.length > 0" class="sa-rt">
    <div class="sa-rt__bar">
      <span class="sa-rt__count">
        {{ rows.length }} 行<template v-if="rows.length > PAGE && !expanded"> · 显示前 {{ PAGE }}</template>
      </span>
      <button type="button" class="sa-rt__csv" @click="exportCsv">导出 CSV</button>
    </div>
    <div class="sa-rt__scroll">
      <table class="sa-rt__table">
        <thead>
          <tr>
            <th
              v-for="col in displayCols"
              :key="col"
              :class="{ 'sa-rt__th--on': sortKey === col }"
              :title="`按「${col}」排序`"
              @click="toggleSort(col)"
            >
              {{ col }}
              <span class="sa-rt__arrow">{{
                sortKey === col ? (sortDir === 'asc' ? '▲' : '▼') : '⇅'
              }}</span>
            </th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(row, ri) in shownRows" :key="ri">
            <td v-for="(col, ci) in displayCols" :key="col">{{ cell(row, col, ci) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <button
      v-if="rows.length > PAGE"
      type="button"
      class="sa-rt__more"
      @click="expanded = !expanded"
    >
      {{ expanded ? '收起' : `展开全部 ${rows.length} 行` }}
    </button>
  </div>
</template>

<style scoped>
.sa-rt {
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-width: 100%;
}
.sa-rt__bar {
  display: flex;
  gap: 10px;
  align-items: center;
  justify-content: space-between;
}
.sa-rt__count {
  font-size: 11.5px;
  color: hsl(var(--muted-foreground));
}
.sa-rt__csv {
  padding: 1px 8px;
  font-size: 11px;
  color: hsl(var(--primary));
  cursor: pointer;
  background: hsl(var(--primary) / 0.1);
  border: 1px solid hsl(var(--primary) / 0.25);
  border-radius: 5px;
}
.sa-rt__csv:hover {
  background: hsl(var(--primary) / 0.16);
}
.sa-rt__scroll {
  max-height: 46vh;
  overflow: auto;
  border: 1px solid hsl(var(--border));
  border-radius: 6px;
}
.sa-rt__table {
  width: max-content;
  min-width: 100%;
  font-size: 11.5px;
  border-collapse: collapse;
}
.sa-rt__table th,
.sa-rt__table td {
  padding: 4px 10px;
  text-align: left;
  white-space: nowrap;
  border-bottom: 1px solid hsl(var(--border));
}
.sa-rt__table th {
  position: sticky;
  top: 0;
  z-index: 1;
  font-weight: 600;
  color: hsl(var(--foreground));
  cursor: pointer;
  user-select: none;
  background: hsl(var(--muted));
  box-shadow: inset 0 -1px 0 hsl(var(--border));
}
.sa-rt__table th:hover {
  background: hsl(var(--muted) / 0.7);
}
.sa-rt__th--on {
  color: hsl(var(--primary));
}
.sa-rt__arrow {
  margin-left: 4px;
  font-size: 9px;
  opacity: 0.55;
}
.sa-rt__table tbody tr:nth-child(even) {
  background: hsl(var(--muted) / 0.35);
}
.sa-rt__table tbody tr:hover {
  background: hsl(var(--primary) / 0.06);
}
.sa-rt__more {
  align-self: flex-start;
  padding: 2px 10px;
  font-size: 11.5px;
  color: hsl(var(--muted-foreground));
  cursor: pointer;
  background: none;
  border: 1px solid hsl(var(--border));
  border-radius: 5px;
}
.sa-rt__more:hover {
  color: hsl(var(--foreground));
  background: hsl(var(--muted) / 0.5);
}
</style>
