<script setup lang="ts">
// 工具事件类型统一走 ./types.ts 单一来源（Phase 4：清掉本地重复 interface——
// 旧本地版缺 runId/toolCallId 是 8 个存量 TS 错误之源；chart 字段为全链路死代码已除，
// 真实图表路径只有正文 ```echarts 围栏 → MessageItem parseSegments）
import type { ToolEvent } from './types';

import { computed, ref } from 'vue';

import ToolResultTable from './ToolResultTable.vue';

const props = defineProps<{ retryable?: boolean; tool: ToolEvent }>();
const emit = defineEmits<{ retry: []; trace: [] }>();
const open = ref(false);
const copiedKey = ref(''); // 复制反馈：'run' / 'call'

async function copyId(text: string, key: string) {
  try {
    await navigator.clipboard?.writeText(text);
    copiedKey.value = key;
    setTimeout(() => {
      if (copiedKey.value === key) copiedKey.value = '';
    }, 1200);
  } catch {
    /* 剪贴板不可用则忽略 */
  }
}

const INTENT_LABEL: Record<string, string> = {
  ask_knowledge: '检索',
  ask_data: '统计',
  report: '简报',
};

const icon = computed(() => {
  const t = props.tool;
  if (t.status === 'error') return '✗';
  if (t.deduped) return '⊘'; // 去重=跳过执行，用中性符号而非绿勾，避免误读成成功
  return t.status === 'done' ? '✓' : '⟳';
});

const statusText = computed(() => {
  const t = props.tool;
  if (t.status === 'error') return t.denialReason || '失败';
  if (t.deduped) return '已去重';
  return t.status === 'done' ? '完成' : '执行中';
});

const argsText = computed(() => {
  const a = props.tool.args;
  if (!a || typeof a !== 'object') return '';
  return Object.entries(a)
    .filter(([, v]) => v !== null && v !== undefined && v !== '')
    .map(([k, v]) => `${k}=${typeof v === 'object' ? JSON.stringify(v) : v}`)
    .join('  ');
});

const coveragePct = computed(() => {
  const c = props.tool.coverage;
  return Array.isArray(c) && c[1] && typeof c[0] === 'number'
    ? Math.round((100 * c[0]) / c[1])
    : 0;
});

const summary = computed(() => {
  const t = props.tool;
  const parts: string[] = [];
  if (t.deduped) parts.push('已去重');
  if (t.denialReason) parts.push(t.denialReason);
  if (typeof t.total === 'number') parts.push(`${t.total} 条`);
  if (Array.isArray(t.rows)) parts.push(`${t.rows.length} 组`);
  if (Array.isArray(t.coverage)) parts.push(`覆盖 ${t.coverage[0]}/${t.coverage[1]} (${coveragePct.value}%)`);
  if (t.subagent && typeof t.toolCount === 'number') parts.push(`${t.toolCount} 工具`);
  if (typeof t.durationMs === 'number') parts.push(`${(t.durationMs / 1000).toFixed(1)}s`);
  return parts.join(' · ');
});

const hasDetail = computed(() => {
  const t = props.tool;
  return !!(
    t.status === 'error' ||
    t.runId ||
    argsText.value ||
    t.sql ||
    (t.params && t.params.length > 0) ||
    (t.rows && t.rows.length > 0) ||
    t.coverage ||
    t.desc ||
    t.errorType ||
    (t.subTrace && t.subTrace.length > 0)
  );
});
</script>

<template>
  <div class="sa-tc" :class="[`sa-tc--${tool.status}`, { 'sa-tc--deduped': tool.deduped }]">
    <button
      type="button"
      class="sa-tc__head"
      :class="{ 'sa-tc__head--clickable': hasDetail }"
      :disabled="!hasDetail"
      :aria-expanded="open"
      :aria-label="`${tool.subagent ? '子助手' : tool.name}：${statusText}`"
      @click="open = !open"
    >
      <span class="sa-tc__icon" aria-hidden="true">{{ icon }}</span>
      <span class="sa-tc__name">{{ tool.subagent ? '子助手' : tool.name }}</span>
      <span v-if="tool.intent && INTENT_LABEL[tool.intent]" class="sa-tc__tag">
        {{ INTENT_LABEL[tool.intent] }}
      </span>
      <span v-if="summary" class="sa-tc__sum">{{ summary }}</span>
      <span v-if="hasDetail" class="sa-tc__chev">{{ open ? '▾' : '▸' }}</span>
    </button>
    <div v-if="tool.status === 'error' && retryable" class="sa-tc__errbar">
      <button type="button" class="sa-tc__retry" @click="emit('retry')">
        ↻ 重试本轮
      </button>
    </div>
    <div v-if="open && hasDetail" class="sa-tc__body">
      <div v-if="tool.desc" class="sa-tc__row"><b>子任务</b><span>{{ tool.desc }}</span></div>
      <div v-if="argsText" class="sa-tc__row"><b>入参</b><code>{{ argsText }}</code></div>
      <div v-if="tool.sql" class="sa-tc__row sa-tc__row--col">
        <b>SQL</b><pre class="sa-tc__sql">{{ tool.sql }}</pre>
      </div>
      <div v-if="tool.params && tool.params.length > 0" class="sa-tc__row">
        <b>绑定参数</b><code>{{ JSON.stringify(tool.params) }}</code>
      </div>
      <div v-if="tool.rows && tool.rows.length > 0" class="sa-tc__row sa-tc__row--col">
        <b>结果</b><ToolResultTable :rows="tool.rows" :columns="tool.columns" />
      </div>
      <div v-if="tool.coverage" class="sa-tc__row">
        <b>覆盖率</b><span>{{ tool.coverage[0] }}/{{ tool.coverage[1] }}（{{ coveragePct }}%）</span>
      </div>
      <div v-if="tool.status === 'error' || tool.errorType" class="sa-tc__row sa-tc__row--err">
        <b>失败原因</b><span>{{ tool.denialReason || tool.errorType || '执行失败' }}</span>
      </div>
      <div v-if="tool.subTrace && tool.subTrace.length > 0" class="sa-tc__row sa-tc__row--col">
        <b>子助手步骤</b>
        <ol class="sa-tc__sub">
          <li v-for="(s, si) in tool.subTrace" :key="si">
            <span class="sa-tc__sub-name">{{ s.name }}</span>
            <span v-if="s.sql" class="sa-tc__sub-meta">SQL</span>
            <span v-if="s.sources && s.sources.length > 0" class="sa-tc__sub-meta">
              {{ s.sources.length }} 来源
            </span>
          </li>
        </ol>
      </div>
      <div v-if="tool.runId" class="sa-tc__row">
        <b>运行 ID</b>
        <code class="sa-tc__id" title="点击复制" @click="copyId(tool.runId, 'run')">{{
          copiedKey === 'run' ? '已复制 ✓' : tool.runId
        }}</code>
        <button type="button" class="sa-tc__trace" @click="emit('trace')">
          run trace ↗
        </button>
      </div>
      <div v-if="tool.toolCallId" class="sa-tc__row">
        <b>调用 ID</b>
        <code class="sa-tc__id" title="点击复制" @click="copyId(tool.toolCallId, 'call')">{{
          copiedKey === 'call' ? '已复制 ✓' : tool.toolCallId
        }}</code>
      </div>
    </div>
  </div>
</template>

<style scoped>
.sa-tc {
  max-width: 100%;
  border: 1px solid hsl(var(--border));
  border-radius: 8px;
  background: hsl(var(--muted) / 0.4);
}
.sa-tc--error {
  border-color: hsl(0 70% 50% / 0.4);
  background: hsl(0 70% 50% / 0.06);
}
.sa-tc--deduped {
  opacity: 0.75;
}
.sa-tc--deduped .sa-tc__icon {
  color: hsl(var(--muted-foreground));
}
.sa-tc__head {
  display: flex;
  gap: 7px;
  align-items: center;
  width: 100%;
  padding: 4px 10px;
  font-size: 12px;
  color: hsl(var(--foreground));
  text-align: left;
  background: none;
  border: none;
}
.sa-tc__head--clickable {
  cursor: pointer;
}
.sa-tc__icon {
  color: hsl(var(--primary));
}
.sa-tc--error .sa-tc__icon {
  color: hsl(0 70% 50%);
}
.sa-tc__name {
  font-weight: 600;
}
.sa-tc__tag {
  padding: 0 6px;
  font-size: 11px;
  color: hsl(var(--primary));
  background: hsl(var(--primary) / 0.12);
  border-radius: 4px;
}
.sa-tc__sum {
  overflow: hidden;
  color: hsl(var(--muted-foreground));
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sa-tc__chev {
  margin-left: auto;
  color: hsl(var(--muted-foreground));
}
.sa-tc__errbar {
  display: flex;
  justify-content: flex-end;
  padding: 0 10px 6px;
}
.sa-tc__retry {
  padding: 2px 10px;
  font-size: 11.5px;
  color: hsl(0 70% 45%);
  cursor: pointer;
  background: hsl(0 70% 50% / 0.08);
  border: 1px solid hsl(0 70% 50% / 0.35);
  border-radius: 6px;
}
.sa-tc__retry:hover {
  background: hsl(0 70% 50% / 0.14);
}
.sa-tc__body {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 8px 10px;
  font-size: 12px;
  border-top: 1px solid hsl(var(--border));
}
.sa-tc__row {
  display: flex;
  gap: 8px;
  align-items: baseline;
}
.sa-tc__row--col {
  flex-direction: column;
  gap: 3px;
  align-items: stretch;
}
.sa-tc__row b {
  flex: 0 0 56px;
  color: hsl(var(--muted-foreground));
  font-weight: 500;
}
.sa-tc__row code {
  word-break: break-all;
}
.sa-tc__row--err span {
  color: hsl(0 70% 45%);
}
.sa-tc__sql {
  margin: 0;
  padding: 6px 8px;
  overflow-x: auto;
  font-size: 11.5px;
  line-height: 1.5;
  background: hsl(var(--muted));
  border-radius: 6px;
}
.sa-tc__sub {
  margin: 0;
  padding-left: 18px;
}
.sa-tc__sub li {
  padding: 1px 0;
}
.sa-tc__sub-name {
  font-weight: 500;
}
.sa-tc__sub-meta {
  margin-left: 6px;
  font-size: 11px;
  color: hsl(var(--muted-foreground));
}
.sa-tc__id {
  cursor: pointer;
  word-break: break-all;
}
.sa-tc__id:hover {
  color: hsl(var(--primary));
  text-decoration: underline dotted;
}
.sa-tc__trace {
  margin-left: auto;
  padding: 0 6px;
  font-size: 11px;
  color: hsl(var(--primary));
  white-space: nowrap;
  cursor: pointer;
  background: none;
  border: none;
}
.sa-tc__trace:hover {
  text-decoration: underline;
}
</style>
