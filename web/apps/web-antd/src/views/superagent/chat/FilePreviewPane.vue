<script setup lang="ts">
import type { AgentFileRef, FilePreviewResponse } from './types';

import { computed, onUnmounted, ref, watch } from 'vue';

import { IconifyIcon } from '@vben/icons';

import { message } from 'ant-design-vue';

import { artifactPreviewUrl, formatBytes } from './fileTypes';

type Fetcher = (url: string, opts?: RequestInit) => Promise<Response>;

const props = defineProps<{
  fetcher: Fetcher;
  file: AgentFileRef | null;
  profileKey?: string;
  project: string;
}>();

const emit = defineEmits<{
  close: [];
  download: [file: AgentFileRef];
}>();

const error = ref('');
const fullscreen = ref(false);
const inlineObjectUrl = ref('');
const limit = ref(200);
const loading = ref(false);
const offset = ref(0);
const preview = ref<FilePreviewResponse | null>(null);
const selectedSheet = ref('');

const title = computed(() => props.file?.name || '文件预览');
const displayPath = computed(() => preview.value?.display_path || props.file?.displayPath || '');
const tablePreview = computed(() => preview.value?.kind === 'table' ? preview.value : null);
const textPreview = computed(() => preview.value?.kind === 'text' ? preview.value : null);
const inlinePreview = computed(() => preview.value?.kind === 'inline' ? preview.value : null);
const unsupportedPreview = computed(() => preview.value?.kind === 'unsupported' ? preview.value : null);

watch(
  () => props.file?.id,
  () => {
    offset.value = 0;
    selectedSheet.value = '';
    loadPreview();
  },
  { immediate: true },
);

onUnmounted(() => revokeInlineObjectUrl());

function requestHeaders(): HeadersInit {
  return {
    'X-Vango-Project': props.project,
    ...(props.profileKey ? { 'X-Vango-Agent-Profile': props.profileKey } : {}),
  };
}

function previewUrl(file: AgentFileRef) {
  if (file.source === 'artifact') return artifactPreviewUrl(file, props.project);
  if (file.source === 'file_center' && file.assetId) return `/v1/file-preview/file-center/${encodeURIComponent(file.assetId)}`;
  return '';
}

async function loadPreview() {
  revokeInlineObjectUrl();
  preview.value = null;
  error.value = '';
  const file = props.file;
  if (!file) return;
  const baseUrl = previewUrl(file);
  if (!baseUrl) {
    preview.value = {
      display_path: file.displayPath,
      kind: 'unsupported',
      name: file.name,
      previewable: false,
      reason: file.status === 'pending' ? 'pending_upload_not_persisted' : 'preview_not_supported',
      size: file.size,
    };
    return;
  }
  const url = new URL(baseUrl, window.location.origin);
  url.searchParams.set('offset', String(offset.value));
  url.searchParams.set('limit', String(limit.value));
  if (selectedSheet.value) url.searchParams.set('sheet', selectedSheet.value);

  loading.value = true;
  try {
    const response = await props.fetcher(`${url.pathname}${url.search}`, {
      headers: requestHeaders(),
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body?.detail || `HTTP ${response.status}`);
    preview.value = body as FilePreviewResponse;
    if (preview.value.kind === 'table' && preview.value.active_sheet) {
      selectedSheet.value = preview.value.active_sheet;
    }
    if (preview.value.kind === 'inline') await loadInline(preview.value.inline_url);
  } catch (err) {
    error.value = err instanceof Error ? err.message : '预览失败';
  } finally {
    loading.value = false;
  }
}

async function loadInline(url: string) {
  const response = await props.fetcher(url, { headers: requestHeaders() });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const blob = await response.blob();
  inlineObjectUrl.value = URL.createObjectURL(blob);
}

function revokeInlineObjectUrl() {
  if (inlineObjectUrl.value) URL.revokeObjectURL(inlineObjectUrl.value);
  inlineObjectUrl.value = '';
}

function setSheet(sheet: string) {
  if (selectedSheet.value === sheet) return;
  selectedSheet.value = sheet;
  offset.value = 0;
  loadPreview();
}

function movePage(delta: number) {
  const next = Math.max(0, offset.value + delta * limit.value);
  if (next === offset.value) return;
  offset.value = next;
  loadPreview();
}

async function shareFile() {
  const text = displayPath.value || title.value;
  try {
    await navigator.clipboard?.writeText(text);
    message.success('已复制文件路径');
  } catch {
    message.warning('复制失败');
  }
}
</script>

<template>
  <aside
    v-if="file"
    class="fpp"
    :class="{ 'fpp--fullscreen': fullscreen }"
    aria-label="文件预览"
  >
    <header class="fpp__head">
      <div class="fpp__title">
        <strong :title="title">{{ title }}</strong>
        <span :title="displayPath">{{ displayPath }}</span>
      </div>
      <div class="fpp__actions">
        <button type="button" :title="fullscreen ? '退出全屏' : '全屏'" @click="fullscreen = !fullscreen">
          <IconifyIcon :icon="fullscreen ? 'lucide:minimize-2' : 'lucide:maximize-2'" />
        </button>
        <button type="button" title="下载" :disabled="!file.downloadable" @click="emit('download', file)">
          <IconifyIcon icon="lucide:download" />
        </button>
        <button type="button" title="分享" @click="shareFile">
          <IconifyIcon icon="lucide:share-2" />
        </button>
        <button type="button" title="关闭" @click="emit('close')">
          <IconifyIcon icon="lucide:x" />
        </button>
      </div>
    </header>

    <div class="fpp__body">
      <div v-if="loading" class="fpp__state">加载预览中...</div>
      <div v-else-if="error" class="fpp__state fpp__state--error">
        <strong>预览失败</strong>
        <span>{{ error }}</span>
        <button v-if="file.downloadable" type="button" @click="emit('download', file)">下载文件</button>
      </div>

      <template v-else-if="tablePreview">
        <div v-if="tablePreview.sheets && tablePreview.sheets.length > 1" class="fpp__sheets">
          <button
            v-for="sheet in tablePreview.sheets"
            :key="sheet"
            type="button"
            :class="{ 'fpp__sheet--active': sheet === tablePreview.active_sheet }"
            @click="setSheet(sheet)"
          >
            {{ sheet }}
          </button>
        </div>
        <div class="fpp__table-meta">
          <span>{{ tablePreview.total_rows || 0 }} 行</span>
          <span v-if="tablePreview.truncated">已分页显示</span>
        </div>
        <div class="fpp__table-wrap">
          <table class="fpp__table">
            <thead>
              <tr>
                <th class="fpp__row-head"></th>
                <th v-for="col in tablePreview.columns" :key="col">{{ col }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, ri) in tablePreview.rows" :key="ri">
                <th class="fpp__row-head">{{ tablePreview.offset + ri + 1 }}</th>
                <td v-for="(_, ci) in tablePreview.columns" :key="ci">
                  {{ row[ci] ?? '' }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="fpp__pager">
          <button type="button" :disabled="offset <= 0" @click="movePage(-1)">上一页</button>
          <span>{{ offset + 1 }} - {{ offset + tablePreview.rows.length }}</span>
          <button
            type="button"
            :disabled="!tablePreview.truncated && offset + tablePreview.rows.length >= (tablePreview.total_rows || 0)"
            @click="movePage(1)"
          >
            下一页
          </button>
        </div>
      </template>

      <pre v-else-if="textPreview" class="fpp__text">{{ textPreview.content }}</pre>

      <object
        v-else-if="inlinePreview && inlineObjectUrl"
        class="fpp__inline"
        :data="inlineObjectUrl"
        :type="inlinePreview.mime_type || file.mimeType"
      />

      <div v-else-if="unsupportedPreview" class="fpp__state">
        <strong>暂不支持在线预览</strong>
        <span>{{ file.name }}</span>
        <span v-if="formatBytes(file.size)">{{ formatBytes(file.size) }}</span>
        <button v-if="file.downloadable" type="button" @click="emit('download', file)">下载文件</button>
      </div>

      <div v-else class="fpp__state">请选择文件</div>
    </div>
  </aside>
</template>

<style scoped>
.fpp {
  display: flex;
  flex: 0 0 min(52vw, 760px);
  flex-direction: column;
  min-width: 420px;
  min-height: 0;
  background: hsl(var(--background));
  border-left: 1px solid hsl(var(--border));
}

.fpp--fullscreen {
  position: fixed;
  inset: 0;
  z-index: 50;
  flex-basis: auto;
  min-width: 0;
}

.fpp__head {
  display: flex;
  gap: 16px;
  align-items: center;
  min-height: 64px;
  padding: 10px 14px 10px 22px;
  border-bottom: 1px solid hsl(var(--border));
}

.fpp__title {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-width: 0;
  gap: 2px;
}

.fpp__title strong,
.fpp__title span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.fpp__title strong {
  font-size: 16px;
  line-height: 22px;
}

.fpp__title span {
  font-size: 12px;
  color: hsl(var(--muted-foreground));
}

.fpp__actions {
  display: flex;
  gap: 4px;
}

.fpp__actions button,
.fpp__pager button,
.fpp__sheets button,
.fpp__state button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 32px;
  height: 32px;
  color: hsl(var(--foreground));
  cursor: pointer;
  background: transparent;
  border: 1px solid transparent;
  border-radius: 7px;
}

.fpp__actions button:hover,
.fpp__pager button:hover,
.fpp__sheets button:hover,
.fpp__state button:hover {
  background: hsl(var(--muted) / 0.65);
  border-color: hsl(var(--border));
}

.fpp__actions button:disabled,
.fpp__pager button:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}

.fpp__body {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 0;
}

.fpp__state {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 10px;
  align-items: center;
  justify-content: center;
  padding: 32px;
  color: hsl(var(--muted-foreground));
  text-align: center;
}

.fpp__state strong {
  color: hsl(var(--foreground));
}

.fpp__state--error strong {
  color: hsl(0 72% 42%);
}

.fpp__sheets {
  display: flex;
  gap: 6px;
  min-height: 44px;
  padding: 8px 12px;
  overflow-x: auto;
  border-bottom: 1px solid hsl(var(--border));
}

.fpp__sheets button {
  width: auto;
  min-width: max-content;
  padding: 0 10px;
  font-size: 12px;
}

.fpp__sheet--active {
  color: hsl(var(--primary)) !important;
  background: hsl(var(--primary) / 0.08) !important;
  border-color: hsl(var(--primary) / 0.26) !important;
}

.fpp__table-meta,
.fpp__pager {
  display: flex;
  gap: 12px;
  align-items: center;
  min-height: 40px;
  padding: 0 14px;
  font-size: 12px;
  color: hsl(var(--muted-foreground));
  border-bottom: 1px solid hsl(var(--border));
}

.fpp__pager {
  justify-content: flex-end;
  border-top: 1px solid hsl(var(--border));
  border-bottom: 0;
}

.fpp__pager button {
  width: auto;
  padding: 0 10px;
}

.fpp__table-wrap {
  flex: 1;
  min-height: 0;
  overflow: auto;
}

.fpp__table {
  min-width: 100%;
  font-size: 13px;
  border-collapse: separate;
  border-spacing: 0;
}

.fpp__table th,
.fpp__table td {
  max-width: 280px;
  padding: 6px 9px;
  overflow: hidden;
  line-height: 20px;
  text-align: left;
  text-overflow: ellipsis;
  white-space: nowrap;
  border-right: 1px solid hsl(var(--border));
  border-bottom: 1px solid hsl(var(--border));
}

.fpp__table thead th {
  position: sticky;
  top: 0;
  z-index: 2;
  font-weight: 650;
  background: hsl(var(--muted) / 0.82);
}

.fpp__row-head {
  position: sticky;
  left: 0;
  z-index: 3;
  width: 52px;
  color: hsl(var(--muted-foreground));
  text-align: right !important;
  background: hsl(var(--muted) / 0.9);
}

.fpp__text {
  flex: 1;
  min-height: 0;
  padding: 16px 18px;
  margin: 0;
  overflow: auto;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 13px;
  line-height: 20px;
  white-space: pre-wrap;
}

.fpp__inline {
  flex: 1;
  width: 100%;
  min-height: 0;
  border: 0;
}

@media (max-width: 960px) {
  .fpp {
    position: fixed;
    inset: 0;
    z-index: 45;
    flex-basis: auto;
    min-width: 0;
  }
}
</style>
