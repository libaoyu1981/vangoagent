<script setup lang="ts">
import type { ColumnAlign, MarkdownTableBlock } from './contentSegments';

import { computed, ref } from 'vue';

import { IconifyIcon } from '@vben/icons';

import { useClipboard } from '@vueuse/core';

import {
  serializeTableCsv,
  serializeTableMarkdown,
  serializeTableTsv,
} from './contentSegments';

const props = defineProps<{
  streaming?: boolean;
  table: MarkdownTableBlock;
}>();

const ROW_LIMIT = 100;

const fullscreen = ref(false);
const status = ref('');
let statusTimer: null | ReturnType<typeof setTimeout> = null;
const { copy } = useClipboard();

const isTruncated = computed(() => props.table.rows.length > ROW_LIMIT);
const shownRows = computed(() =>
  isTruncated.value ? props.table.rows.slice(0, ROW_LIMIT) : props.table.rows,
);

function cellClass(align: ColumnAlign | undefined) {
  return {
    'sa-tbl__cell--center': align === 'center',
    'sa-tbl__cell--right': align === 'right',
  };
}

function setStatus(text: string) {
  status.value = text;
  if (statusTimer) clearTimeout(statusTimer);
  statusTimer = globalThis.setTimeout(() => {
    status.value = '';
    statusTimer = null;
  }, 1400);
}

function safeFilename(ext: string) {
  const base = (props.table.title || 'agent-table')
    .replace(/[\\/:*?"<>|]/g, '_')
    .replace(/\s+/g, '-')
    .slice(0, 64);
  return `${base || 'agent-table'}.${ext}`;
}

async function copyTsv() {
  await copy(serializeTableTsv(props.table));
  setStatus('已复制 TSV');
}

async function copyMarkdown() {
  await copy(serializeTableMarkdown(props.table));
  setStatus('已复制 Markdown');
}

function exportCsv() {
  const blob = new Blob([serializeTableCsv(props.table, true)], {
    type: 'text/csv;charset=utf-8',
  });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = safeFilename('csv');
  document.body.append(link);
  link.click();
  link.remove();
  globalThis.setTimeout(() => URL.revokeObjectURL(url), 10_000);
  setStatus('CSV 已导出');
}
</script>

<template>
  <section class="sa-tbl" :aria-label="table.title || '数据表格'">
    <div class="sa-tbl__bar">
      <div class="sa-tbl__heading">
        <div class="sa-tbl__title">
          <IconifyIcon icon="lucide:table-2" />
          <span>{{ table.title || '数据表格' }}</span>
        </div>
        <span class="sa-tbl__meta">{{ table.rows.length }} 行 · {{ table.columns.length }} 列</span>
        <span v-if="isTruncated" class="sa-tbl__meta">正文显示前 {{ ROW_LIMIT }} 行</span>
      </div>
      <div class="sa-tbl__actions">
        <span v-if="status" class="sa-tbl__status">{{ status }}</span>
        <button
          type="button"
          class="sa-tbl__btn"
          title="复制为 TSV，可直接粘贴到 Excel"
          :disabled="streaming"
          @click="copyTsv"
        >
          <IconifyIcon icon="lucide:copy" />
          <span>复制</span>
        </button>
        <button
          type="button"
          class="sa-tbl__btn"
          title="导出 CSV"
          :disabled="streaming"
          @click="exportCsv"
        >
          <IconifyIcon icon="lucide:file-down" />
          <span>CSV</span>
        </button>
        <button
          type="button"
          class="sa-tbl__btn"
          title="复制 Markdown 表格"
          :disabled="streaming"
          @click="copyMarkdown"
        >
          <IconifyIcon icon="lucide:file-type-2" />
          <span>MD</span>
        </button>
        <button
          type="button"
          class="sa-tbl__btn sa-tbl__btn--icon"
          title="放大查看"
          @click="fullscreen = true"
        >
          <IconifyIcon icon="lucide:maximize-2" />
        </button>
      </div>
    </div>

    <div class="sa-tbl__scroll">
      <table class="sa-tbl__table">
        <thead>
          <tr>
            <th
              v-for="(col, ci) in table.columns"
              :key="`${ci}-${col}`"
              :class="cellClass(table.align[ci])"
              :title="col"
            >
              {{ col }}
            </th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(row, ri) in shownRows" :key="ri">
            <td
              v-for="ci in table.columns.length"
              :key="`${ri}-${ci}`"
              :class="cellClass(table.align[ci - 1])"
              :title="row[ci - 1] || ''"
            >
              {{ row[ci - 1] || '' }}
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-if="isTruncated" class="sa-tbl__hint">
      表格较长，正文仅渲染前 {{ ROW_LIMIT }} 行；复制或导出会包含完整 {{ table.rows.length }} 行。
    </div>
  </section>

  <div
    v-if="fullscreen"
    class="sa-tbl-modal"
    role="dialog"
    aria-modal="true"
    :aria-label="`${table.title || '数据表格'} 放大查看`"
    tabindex="-1"
    @click.self="fullscreen = false"
    @keydown.esc="fullscreen = false"
  >
    <section class="sa-tbl-modal__panel">
      <div class="sa-tbl-modal__bar">
        <div class="sa-tbl__heading">
          <div class="sa-tbl__title">
            <IconifyIcon icon="lucide:table-2" />
            <span>{{ table.title || '数据表格' }}</span>
          </div>
          <span class="sa-tbl__meta">{{ table.rows.length }} 行 · {{ table.columns.length }} 列</span>
        </div>
        <button
          type="button"
          class="sa-tbl__btn sa-tbl__btn--icon"
          title="关闭"
          @click="fullscreen = false"
        >
          <IconifyIcon icon="lucide:x" />
        </button>
      </div>
      <div class="sa-tbl-modal__scroll">
        <table class="sa-tbl__table">
          <thead>
            <tr>
              <th
                v-for="(col, ci) in table.columns"
                :key="`${ci}-${col}`"
                :class="cellClass(table.align[ci])"
                :title="col"
              >
                {{ col }}
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, ri) in table.rows" :key="ri">
              <td
                v-for="ci in table.columns.length"
                :key="`${ri}-${ci}`"
                :class="cellClass(table.align[ci - 1])"
                :title="row[ci - 1] || ''"
              >
                {{ row[ci - 1] || '' }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>

<style scoped>
.sa-tbl {
  max-width: 100%;
  overflow: hidden;
  border: 1px solid var(--sa-border, hsl(var(--border)));
  border-radius: 8px;
}

.sa-tbl__bar,
.sa-tbl-modal__bar {
  display: flex;
  gap: 10px;
  align-items: center;
  justify-content: space-between;
  min-height: 40px;
  padding: 6px 10px 6px 12px;
  border-bottom: 1px solid var(--sa-border, hsl(var(--border)));
}

.sa-tbl__heading {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 10px;
  align-items: center;
  min-width: 0;
}

.sa-tbl__title {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  min-width: 0;
  font-size: 14px;
  font-weight: 650;
  line-height: 20px;
  color: var(--sa-text-1, hsl(var(--foreground)));
}

.sa-tbl__title span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sa-tbl__meta,
.sa-tbl__status,
.sa-tbl__hint {
  font-size: 12px;
  line-height: 18px;
  color: var(--sa-text-2, hsl(var(--muted-foreground)));
}

.sa-tbl__status {
  color: hsl(var(--primary));
}

.sa-tbl__actions {
  display: flex;
  flex: 0 0 auto;
  gap: 4px;
  align-items: center;
}

.sa-tbl__btn {
  display: inline-flex;
  gap: 4px;
  align-items: center;
  justify-content: center;
  min-height: 32px;
  padding: 5px 10px;
  font-size: 12px;
  line-height: 18px;
  color: var(--sa-text-2, hsl(var(--muted-foreground)));
  cursor: pointer;
  background: transparent;
  border: 1px solid transparent;
  border-radius: 6px;
}

.sa-tbl__btn:hover {
  color: var(--sa-text-1, hsl(var(--foreground)));
  background: var(--sa-sunk, hsl(var(--accent)));
  border-color: var(--sa-border, hsl(var(--border)));
}

.sa-tbl__btn:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}

.sa-tbl__btn--icon {
  width: 32px;
  padding: 0;
}

.sa-tbl__scroll {
  max-width: 100%;
  max-height: 56vh;
  overflow: auto;
  box-shadow: inset -12px 0 12px -14px hsl(var(--foreground) / 0.3);
}

.sa-tbl__table {
  width: max-content;
  min-width: 100%;
  font-size: 14px;
  line-height: 21px;
  border-collapse: collapse;
}

.sa-tbl__table th,
.sa-tbl__table td {
  max-width: 280px;
  min-width: 96px;
  padding: 10px 12px;
  overflow: hidden;
  text-align: left;
  text-overflow: ellipsis;
  white-space: nowrap;
  border: none;
  border-bottom: 1px solid var(--sa-border, hsl(var(--border)));
}

.sa-tbl__table th:first-child,
.sa-tbl__table td:first-child {
  min-width: 160px;
}

.sa-tbl__table th {
  position: sticky;
  top: 0;
  z-index: 1;
  font-weight: 700;
  color: var(--sa-text-1, hsl(var(--foreground)));
  background: var(--sa-bg, hsl(var(--background)));
  box-shadow: inset 0 -1px 0 var(--sa-border-strong, hsl(var(--border)));
}

.sa-tbl__table tbody tr:nth-child(even) {
  background: hsl(var(--foreground) / 0.025);
}

.sa-tbl__table tbody tr:hover {
  background: hsl(var(--foreground) / 0.05);
}

.sa-tbl__cell--right {
  text-align: right !important;
  font-variant-numeric: tabular-nums;
}

.sa-tbl__cell--center {
  text-align: center !important;
}

.sa-tbl__hint {
  padding: 6px 12px;
  border-top: 1px solid var(--sa-border, hsl(var(--border)));
}

.sa-tbl-modal {
  position: fixed;
  inset: 0;
  z-index: 1000;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 28px;
  background: rgb(0 0 0 / 45%);
}

.sa-tbl-modal__panel {
  display: flex;
  flex-direction: column;
  width: min(1180px, 96vw);
  max-height: 88vh;
  overflow: hidden;
  background: var(--sa-bg, hsl(var(--background)));
  border: 1px solid var(--sa-border-strong, hsl(var(--border)));
  border-radius: 10px;
  box-shadow: 0 18px 60px rgb(0 0 0 / 22%);
}

.sa-tbl-modal__scroll {
  overflow: auto;
}

@media (max-width: 640px) {
  .sa-tbl__bar,
  .sa-tbl-modal__bar {
    align-items: flex-start;
  }

  .sa-tbl__actions {
    flex-wrap: wrap;
    justify-content: flex-end;
  }

  .sa-tbl__btn span {
    display: none;
  }
}
</style>
