<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';

import { IconifyIcon } from '@vben/icons';

import { Button, message, Popconfirm } from 'ant-design-vue';

import { fmtTime } from './message';

type Fetcher = (url: string, opts?: RequestInit) => Promise<Response>;

interface FileAsset {
  acl_scope: string;
  agent_availability?: AgentAvailability;
  asset_id: string;
  chunk_count: number;
  created_at: string;
  data_scope_version: string;
  error_code: string;
  error_detail: string;
  ext: string;
  job?: FileJob;
  knowledge_id: string;
  mime_type: string;
  original_name: string;
  owner_user_id: string;
  profile_key: string;
  project: string;
  provider: {
    dataset_bound: boolean;
    document_bound: boolean;
    name: string;
  };
  provider_progress: number;
  provider_progress_msg: string;
  provider_run: string;
  safe_name: string;
  sensitivity: string;
  size_bytes: number;
  status: string;
  token_count: number;
  updated_at: string;
}

interface FileJob {
  attempts: number;
  error_code: string;
  error_detail: string;
  finished_at: null | string;
  job_id: string;
  max_attempts: number;
  next_run_at: string;
  started_at: null | string;
  status: string;
  step: string;
}

interface FileSpace {
  agent_availability?: AgentAvailability;
  asset_count: number;
  display_name: string;
  failed_count: number;
  knowledge_id: string;
  processing_count: number;
  profile_key: string;
  project: string;
  provider: string;
  provider_dataset_bound: boolean;
  ready_count: number;
  status: string;
}

interface AgentAvailability {
  available: boolean;
  knowledge_id: string;
  label: string;
  reason: string;
}

interface FileSummary {
  disabled: number;
  failed: number;
  processing: number;
  queued_jobs: number;
  ready: number;
  total: number;
}

const props = defineProps<{
  fetcher: Fetcher;
  profileKey: string;
  project: string;
}>();

const fileInput = ref<HTMLInputElement | null>(null);
const assets = ref<FileAsset[]>([]);
const spaces = ref<FileSpace[]>([]);
const summary = ref<FileSummary>({
  disabled: 0,
  failed: 0,
  processing: 0,
  queued_jobs: 0,
  ready: 0,
  total: 0,
});
const selected = ref<FileAsset | null>(null);
const statusFilter = ref('all');
const loading = ref(false);
const uploading = ref(false);
let pollTimer: ReturnType<typeof setInterval> | undefined;

const statusOptions = [
  { label: '全部文件', value: 'all' },
  { label: '已入库', value: 'ready' },
  { label: '处理中', value: 'processing' },
  { label: '待发布', value: 'pending_review' },
  { label: '失败', value: 'failed' },
  { label: '已禁用', value: 'disabled' },
];

const activeSpace = computed(() => spaces.value[0]);
const hasRunningJobs = computed(() =>
  assets.value.some((item) =>
    ['processing', 'uploading'].includes(item.status) ||
    ['queued', 'running'].includes(item.job?.status || ''),
  ),
);
const visibleAssets = computed(() => assets.value);

onMounted(() => {
  refresh();
  pollTimer = setInterval(() => {
    if (hasRunningJobs.value) refresh({ silent: true });
  }, 5000);
});

onUnmounted(() => {
  if (pollTimer) clearInterval(pollTimer);
});

watch(
  () => props.project,
  () => {
    selected.value = null;
    refresh();
  },
);

async function req(path: string, opts: RequestInit = {}) {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    'X-Vango-Project': props.project,
    ...((opts.headers as Record<string, string>) || {}),
  };
  const r = await props.fetcher(`/v1${path}`, { ...opts, headers });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(String(body?.detail || `HTTP ${r.status}`));
  return body;
}

async function refresh(options: { silent?: boolean } = {}) {
  if (!options.silent) loading.value = true;
  try {
    const query = new URLSearchParams();
    if (statusFilter.value !== 'all') query.set('status', statusFilter.value);
    const [spaceBody, fileBody] = await Promise.all([
      req('/files/spaces'),
      req(`/files${query.toString() ? `?${query.toString()}` : ''}`),
    ]);
    spaces.value = spaceBody?.data || [];
    assets.value = fileBody?.data || [];
    summary.value = fileBody?.summary || summary.value;
    if (selected.value) {
      selected.value = assets.value.find((item) => item.asset_id === selected.value?.asset_id) || null;
    }
  } catch (error) {
    if (!options.silent) message.error(error instanceof Error ? error.message : '加载文件失败');
  } finally {
    loading.value = false;
  }
}

function openUpload() {
  fileInput.value?.click();
}

function setStatusFilter(value: string) {
  if (statusFilter.value === value) return;
  statusFilter.value = value;
  refresh();
}

async function onFilesChange(event: Event) {
  const input = event.target as HTMLInputElement;
  const files = [...(input.files || [])];
  input.value = '';
  if (files.length === 0) return;
  const fd = new FormData();
  for (const file of files) fd.append('files', file);
  fd.append('sensitivity', 'internal');
  uploading.value = true;
  try {
    const r = await props.fetcher('/v1/files/upload', {
      body: fd,
      headers: {
        'X-Vango-Project': props.project,
      },
      method: 'POST',
    });
    const body = await r.json().catch(() => ({}));
    if (!r.ok) {
      message.error(body?.detail || '上传失败');
      return;
    }
    const rows = body?.data || [];
    const failed = rows.filter((item: any) => !item.ok);
    if (failed.length > 0) {
      message.warning(`已接收 ${rows.length - failed.length} 个文件，${failed.length} 个失败`);
    } else {
      message.success(`已接收 ${rows.length} 个文件，开始入库`);
    }
    await refresh({ silent: true });
  } catch {
    message.error('上传失败，请检查网络或文件格式');
  } finally {
    uploading.value = false;
  }
}

async function mutate(asset: FileAsset, action: 'disable' | 'publish' | 'reindex') {
  try {
    await req(`/files/${asset.asset_id}/${action}`, {
      body: JSON.stringify({ reason: 'user_action' }),
      method: 'POST',
    });
    message.success(actionText(action));
    await refresh({ silent: true });
  } catch (error) {
    message.error(error instanceof Error ? error.message : '操作失败');
  }
}

async function remove(asset: FileAsset) {
  try {
    await req(`/files/${asset.asset_id}?reason=user_action`, { method: 'DELETE' });
    message.success('文件已删除');
    if (selected.value?.asset_id === asset.asset_id) selected.value = null;
    await refresh({ silent: true });
  } catch (error) {
    message.error(error instanceof Error ? error.message : '删除失败');
  }
}

function actionText(action: 'disable' | 'publish' | 'reindex') {
  if (action === 'disable') return '文件已禁用';
  if (action === 'publish') return '文件已发布';
  return '已重新提交索引';
}

function statusText(status: string) {
  const map: Record<string, string> = {
    disabled: '已禁用',
    failed: '失败',
    pending_review: '待发布',
    processing: '处理中',
    ready: '已入库',
    uploading: '上传中',
  };
  return map[status] || status || '--';
}

function stepText(asset: FileAsset) {
  const step = asset.job?.step || '';
  const map: Record<string, string> = {
    done: '完成',
    ensure_dataset: '准备知识库',
    parse: '解析向量化',
    queued: '排队中',
    upload_to_provider: '上传到 RAGFlow',
    write_metadata: '写入元数据',
  };
  if (asset.status === 'ready') return '可检索';
  if (asset.status === 'failed') return asset.error_code || '失败';
  if (asset.status === 'disabled') return '本地已屏蔽';
  return map[step] || asset.provider_progress_msg || '--';
}

function progressText(asset: FileAsset) {
  if (asset.status === 'ready') return '100%';
  if (!['processing', 'uploading'].includes(asset.status)) return '--';
  const n = Math.round(Number(asset.provider_progress || 0) * 100);
  return n > 0 ? `${Math.min(n, 99)}%` : stepText(asset);
}

function availabilityText(item?: FileAsset | FileSpace) {
  if ((item as FileAsset | undefined)?.status === 'ready') return '可检索';
  if ((item as FileSpace | undefined)?.provider_dataset_bound) return '已绑定';
  return item?.agent_availability?.label || '--';
}

function availabilityReason(item?: FileAsset | FileSpace) {
  return item?.agent_availability?.reason || '';
}

function fileIcon(asset: FileAsset) {
  if (asset.ext === '.pdf') return 'lucide:file-text';
  if (['.xlsx', '.csv'].includes(asset.ext)) return 'lucide:table-2';
  if (['.md', '.txt'].includes(asset.ext)) return 'lucide:file-type-2';
  return 'lucide:file';
}

function formatBytes(value: number) {
  const size = Number(value || 0);
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / 1024 / 1024).toFixed(1)} MB`;
}
</script>

<template>
  <section class="fcp">
    <header class="fcp__header">
      <div class="fcp__title-row">
        <h1>文件管理</h1>
        <div class="fcp__tabs" role="tablist" aria-label="文件状态筛选">
          <button
            v-for="option in statusOptions"
            :key="option.value"
            type="button"
            :aria-selected="statusFilter === option.value"
            :class="{ 'fcp__tab--active': statusFilter === option.value }"
            @click="setStatusFilter(option.value)"
          >
            {{ option.label }}
          </button>
        </div>
      </div>
      <div class="fcp__head-actions">
        <Button class="fcp__ghost" :loading="loading" @click="refresh()">
          <IconifyIcon icon="lucide:refresh-cw" />
          刷新
        </Button>
        <Button class="fcp__upload" type="primary" :loading="uploading" @click="openUpload">
          <IconifyIcon icon="lucide:upload" />
          上传文件
        </Button>
        <input
          ref="fileInput"
          class="fcp__file-input"
          multiple
          type="file"
          accept=".pdf,.docx,.txt,.md,.markdown,.csv,.json,.xlsx"
          @change="onFilesChange"
        />
      </div>
    </header>

    <section class="fcp__space">
      <div class="fcp__space-main">
        <span class="fcp__space-icon">
          <IconifyIcon icon="lucide:database-zap" />
        </span>
        <div>
          <strong>{{ activeSpace?.knowledge_id || `${project}_default_files` }}</strong>
          <span>
            RAGFlow {{ activeSpace?.provider_dataset_bound ? '已绑定' : '待绑定' }} ·
            {{ summary.ready }} 个可检索 · {{ summary.processing }} 个处理中
          </span>
          <span>
            检索状态：{{ availabilityText(activeSpace) }}
          </span>
        </div>
      </div>
      <div class="fcp__stats">
        <span>全部 <b>{{ summary.total }}</b></span>
        <span>失败 <b>{{ summary.failed }}</b></span>
        <span>队列 <b>{{ summary.queued_jobs }}</b></span>
      </div>
    </section>

    <section class="fcp__toolbar">
      <span class="fcp__hint">
        元数据隔离：{{ project }} / default
      </span>
    </section>

    <section class="fcp__body">
      <div class="fcp__table-wrap">
        <table class="fcp__table">
          <thead>
            <tr>
              <th>文件</th>
              <th>状态</th>
              <th>检索状态</th>
              <th>索引进度</th>
              <th>分片</th>
              <th>上传时间</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="loading">
              <td colspan="7" class="fcp__empty">加载中...</td>
            </tr>
            <tr v-else-if="visibleAssets.length === 0">
              <td colspan="7" class="fcp__empty">暂无文件</td>
            </tr>
            <tr
              v-for="asset in visibleAssets"
              v-else
              :key="asset.asset_id"
              :class="{ 'fcp__row--active': selected?.asset_id === asset.asset_id }"
              @click="selected = asset"
            >
              <td>
                <div class="fcp__file-cell">
                  <span class="fcp__file-icon">
                    <IconifyIcon :icon="fileIcon(asset)" />
                  </span>
                  <div>
                    <strong>{{ asset.original_name }}</strong>
                    <span>{{ formatBytes(asset.size_bytes) }} · {{ asset.sensitivity }}</span>
                  </div>
                </div>
              </td>
              <td>
                <span class="fcp-status" :class="`fcp-status--${asset.status}`">
                  {{ statusText(asset.status) }}
                </span>
              </td>
              <td>
                <span
                  class="fcp-availability"
                  :class="{ 'fcp-availability--ok': asset.agent_availability?.available }"
                  :title="availabilityReason(asset)"
                >
                  {{ availabilityText(asset) }}
                </span>
              </td>
              <td>{{ progressText(asset) }}</td>
              <td>{{ asset.chunk_count || '--' }}</td>
              <td>{{ fmtTime(asset.created_at) }}</td>
              <td>
                <div class="fcp__actions" @click.stop>
                  <button type="button" title="重新索引" @click="mutate(asset, 'reindex')">
                    <IconifyIcon icon="lucide:rotate-cw" />
                  </button>
                  <button
                    v-if="asset.status === 'pending_review' || asset.status === 'failed'"
                    type="button"
                    title="发布"
                    @click="mutate(asset, 'publish')"
                  >
                    <IconifyIcon icon="lucide:check" />
                  </button>
                  <button
                    v-if="asset.status !== 'disabled'"
                    type="button"
                    title="禁用"
                    @click="mutate(asset, 'disable')"
                  >
                    <IconifyIcon icon="lucide:ban" />
                  </button>
                  <Popconfirm title="删除该文件？" @confirm="remove(asset)">
                    <button type="button" title="删除">
                      <IconifyIcon icon="lucide:trash-2" />
                    </button>
                  </Popconfirm>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <aside class="fcp__detail">
        <template v-if="selected">
          <div class="fcp__detail-head">
            <span class="fcp__file-icon fcp__file-icon--large">
              <IconifyIcon :icon="fileIcon(selected)" />
            </span>
            <div>
              <h2>{{ selected.original_name }}</h2>
              <span>{{ selected.asset_id }}</span>
            </div>
          </div>
          <div class="fcp__detail-grid">
            <span>状态</span><b>{{ statusText(selected.status) }}</b>
            <span>当前步骤</span><b>{{ stepText(selected) }}</b>
            <span>检索状态</span><b :title="availabilityReason(selected)">{{ availabilityText(selected) }}</b>
            <span>知识空间</span><b>{{ selected.knowledge_id }}</b>
            <span>ACL</span><b>{{ selected.acl_scope }}</b>
            <span>RAGFlow</span><b>{{ selected.provider.document_bound ? '文档已绑定' : '待绑定' }}</b>
            <span>更新时间</span><b>{{ fmtTime(selected.updated_at) }}</b>
          </div>
          <p v-if="selected.error_detail" class="fcp__error">
            {{ selected.error_detail }}
          </p>
        </template>
        <template v-else>
          <div class="fcp__placeholder">
            <IconifyIcon icon="lucide:panel-right-open" />
            <span>选择一个文件查看入库状态</span>
          </div>
        </template>
      </aside>
    </section>
  </section>
</template>

<style scoped>
.fcp {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  padding: 42px 48px 36px;
  overflow: auto;
  background: hsl(var(--background));
  color: hsl(var(--foreground));
}

.fcp__header,
.fcp__space,
.fcp__toolbar,
.fcp__body {
  width: 100%;
  margin-right: 0;
  margin-left: 0;
}

.fcp__header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 24px;
  margin-bottom: 28px;
}

.fcp__header h1 {
  margin: 0;
  font-size: 28px;
  font-weight: 650;
  line-height: 1.2;
}

.fcp__title-row {
  display: flex;
  align-items: center;
  gap: 18px;
  min-width: 0;
}

.fcp__head-actions {
  display: flex;
  gap: 12px;
}

.fcp__head-actions :deep(.ant-btn) {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  height: 40px;
  padding: 0 18px;
  border-radius: 8px;
  font-size: 14px;
  font-weight: 600;
  line-height: 1;
  box-shadow: none;
}

.fcp__ghost {
  background: hsl(var(--background));
  border-color: hsl(var(--foreground) / 0.1);
}

.fcp__upload {
  border: 0;
  color: hsl(var(--background));
  background: hsl(var(--foreground));
  box-shadow: none;
}

.fcp__file-input {
  display: none;
}

.fcp__space {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  min-height: 92px;
  padding: 18px 20px;
  margin-bottom: 18px;
  background: hsl(var(--foreground) / 0.018);
  border: 1px solid hsl(var(--foreground) / 0.08);
  border-radius: 8px;
}

.fcp__space-main,
.fcp__file-cell,
.fcp__detail-head {
  display: flex;
  align-items: center;
  min-width: 0;
  gap: 14px;
}

.fcp__space-icon,
.fcp__file-icon {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  border-radius: 8px;
  color: hsl(222 42% 42%);
  background: hsl(226 82% 96%);
  font-size: 18px;
}

.fcp__space-main strong,
.fcp__file-cell strong {
  display: block;
  overflow: hidden;
  font-size: 15px;
  font-weight: 650;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.fcp__space-main span,
.fcp__file-cell span,
.fcp__detail-head span {
  display: block;
  margin-top: 4px;
  overflow: hidden;
  font-size: 13px;
  color: hsl(var(--foreground) / 0.48);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.fcp__stats {
  display: flex;
  gap: 18px;
  font-size: 13px;
  color: hsl(var(--foreground) / 0.48);
}

.fcp__stats b {
  margin-left: 4px;
  color: hsl(var(--foreground));
}

.fcp__toolbar {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  margin-bottom: 12px;
}

.fcp__tabs {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  width: fit-content;
  padding: 4px;
  background: hsl(var(--foreground) / 0.04);
  border-radius: 8px;
}

.fcp__tabs button {
  height: 32px;
  padding: 0 14px;
  font-size: 14px;
  font-weight: 500;
  color: hsl(var(--foreground) / 0.62);
  cursor: pointer;
  background: transparent;
  border: none;
  border-radius: 6px;
  white-space: nowrap;
}

.fcp__tabs .fcp__tab--active {
  color: hsl(var(--foreground));
  background: hsl(var(--background));
  box-shadow: 0 1px 4px hsl(0 0% 0% / 0.05);
}

.fcp__hint {
  font-size: 13px;
  color: hsl(var(--foreground) / 0.48);
}

.fcp__body {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 340px;
  gap: 18px;
  min-height: 0;
}

.fcp__table-wrap,
.fcp__detail {
  background: hsl(var(--background));
  border: 1px solid hsl(var(--foreground) / 0.08);
  border-radius: 8px;
}

.fcp__table-wrap {
  overflow-x: auto;
  overflow-y: hidden;
}

.fcp__table {
  width: 100%;
  min-width: 1120px;
  border-collapse: collapse;
  table-layout: fixed;
}

.fcp__table th,
.fcp__table td {
  height: 64px;
  padding: 0 18px;
  color: hsl(var(--foreground) / 0.78);
  font-size: 14px;
  text-align: left;
  border-bottom: 1px solid hsl(var(--foreground) / 0.06);
  vertical-align: middle;
}

.fcp__table th {
  height: 46px;
  color: hsl(var(--foreground) / 0.58);
  font-weight: 650;
}

.fcp__table th:nth-child(2) {
  width: 110px;
}

.fcp__table th:nth-child(3) {
  width: 126px;
}

.fcp__table th:nth-child(4) {
  width: 118px;
}

.fcp__table th:nth-child(5) {
  width: 78px;
}

.fcp__table th:nth-child(6) {
  width: 128px;
}

.fcp__table th:nth-child(7) {
  width: 142px;
}

.fcp__table tbody tr {
  cursor: pointer;
}

.fcp__table tbody tr:hover,
.fcp__row--active {
  background: hsl(var(--foreground) / 0.025);
}

.fcp__empty {
  color: hsl(var(--foreground) / 0.42);
  text-align: center !important;
}

.fcp__file-cell > div {
  min-width: 0;
}

.fcp-status {
  display: inline-flex;
  align-items: center;
  max-width: 100%;
  height: 26px;
  padding: 0 10px;
  overflow: hidden;
  border-radius: 13px;
  color: hsl(var(--foreground) / 0.58);
  background: hsl(var(--foreground) / 0.045);
  font-size: 12px;
  font-weight: 650;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.fcp-status--ready {
  color: hsl(142 45% 34%);
  background: hsl(140 44% 95%);
}

.fcp-status--processing,
.fcp-status--uploading {
  color: hsl(216 62% 42%);
  background: hsl(214 100% 96%);
}

.fcp-status--pending_review {
  color: hsl(38 66% 36%);
  background: hsl(38 90% 95%);
}

.fcp-status--failed {
  color: hsl(0 58% 44%);
  background: hsl(0 76% 96%);
}

.fcp-status--disabled {
  color: hsl(var(--foreground) / 0.52);
  background: hsl(var(--foreground) / 0.045);
}

.fcp-availability {
  display: inline-flex;
  align-items: center;
  max-width: 128px;
  height: 26px;
  padding: 0 10px;
  overflow: hidden;
  border-radius: 13px;
  color: hsl(38 66% 36%);
  background: hsl(38 90% 95%);
  font-size: 12px;
  font-weight: 650;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.fcp-availability--ok {
  color: hsl(142 45% 34%);
  background: hsl(140 44% 95%);
}

.fcp__actions {
  display: flex;
  gap: 8px;
}

.fcp__actions button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border: 0;
  border-radius: 50%;
  background: transparent;
  color: hsl(var(--foreground) / 0.68);
  cursor: pointer;
}

.fcp__actions button:hover {
  background: hsl(var(--foreground) / 0.06);
}

.fcp__detail {
  overflow: hidden;
  min-height: 360px;
  padding: 22px;
}

.fcp__file-icon--large {
  width: 42px;
  height: 42px;
  font-size: 21px;
}

.fcp__detail-head h2 {
  max-width: 240px;
  margin: 0;
  overflow: hidden;
  font-size: 18px;
  font-weight: 650;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.fcp__detail-grid {
  display: grid;
  grid-template-columns: 82px minmax(0, 1fr);
  row-gap: 14px;
  margin-top: 26px;
  font-size: 13px;
}

.fcp__detail-grid span {
  color: hsl(var(--foreground) / 0.48);
}

.fcp__detail-grid b {
  min-width: 0;
  overflow: hidden;
  font-weight: 600;
  color: hsl(var(--foreground) / 0.82);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.fcp__error {
  padding: 10px 12px;
  margin-top: 22px;
  border-radius: 6px;
  color: hsl(0 58% 44%);
  background: hsl(0 76% 96%);
  font-size: 13px;
}

.fcp__placeholder {
  display: flex;
  height: 100%;
  min-height: 300px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  font-size: 14px;
  color: hsl(var(--foreground) / 0.42);
}

.fcp__placeholder svg {
  font-size: 26px;
}

@media (max-width: 1100px) {
  .fcp {
    padding: 32px 22px;
  }

  .fcp__body {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 720px) {
  .fcp__header,
  .fcp__space,
  .fcp__toolbar {
    align-items: stretch;
    flex-direction: column;
  }

  .fcp__head-actions,
  .fcp__stats {
    flex-wrap: wrap;
  }

  .fcp__title-row {
    align-items: flex-start;
    flex-direction: column;
  }

  .fcp__tabs {
    width: 100%;
    overflow-x: auto;
  }

  .fcp__tabs button {
    flex: 0 0 auto;
  }

  .fcp__table-wrap {
    overflow-x: auto;
  }

  .fcp__table {
    min-width: 980px;
  }
}
</style>
