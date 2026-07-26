<script setup lang="ts">
import type { FileArtifact } from './types';

import { computed, onMounted, onUnmounted, ref, watch } from 'vue';

import { IconifyIcon } from '@vben/icons';

import { message } from 'ant-design-vue';

import ArtifactCards from './ArtifactCards.vue';
import { mergeArtifactList, normalizeArtifactList } from './message';

type Fetcher = (url: string, opts?: RequestInit) => Promise<Response>;

interface BackgroundJobEvent {
  created_at?: string;
  event_type?: string;
  payload?: Record<string, any>;
  payload_json?: string;
  run_id?: string;
  seq?: number;
}

interface BackgroundJobSummary {
  agent_profile?: string;
  event_count?: number;
  events?: BackgroundJobEvent[];
  entrypoint?: string;
  in_memory?: boolean;
  job_id: string;
  label?: string;
  last_event_type?: string;
  last_payload?: Record<string, any>;
  live_status?: string;
  pid?: number;
  project?: string;
  returncode?: number;
  run_id?: string;
  skill?: string;
  started_at?: string;
  status?: string;
  tenant_id?: string;
  thread_id?: string;
  updated_at?: string;
  user_id?: string;
}

const props = defineProps<{
  fetcher: Fetcher;
  focusJobId?: string;
  profileKey?: string;
  project: string;
}>();

const emit = defineEmits<{
  close: [];
  downloadArtifact: [artifact: FileArtifact];
  openTrace: [runId: string];
}>();

const jobs = ref<BackgroundJobSummary[]>([]);
const selectedJobId = ref('');
const detail = ref<BackgroundJobSummary | null>(null);
const loading = ref(false);
const detailLoading = ref(false);
let timer: number | undefined;

const selectedJob = computed(
  () => detail.value || jobs.value.find((job) => job.job_id === selectedJobId.value) || null,
);

const jobArtifacts = computed(() => {
  let out: FileArtifact[] = [];
  const add = (items: any) => {
    out = mergeArtifactList(out, normalizeArtifactList(items));
  };
  add(selectedJob.value?.last_payload?.artifacts);
  for (const event of detail.value?.events || []) {
    add(payloadOf(event).artifacts);
  }
  return out;
});

const canCancel = computed(() =>
  ['queued', 'running', 'cancel_requested'].includes(selectedJob.value?.status || ''),
);

const canRetry = computed(() =>
  selectedJob.value?.status === 'interrupted' || selectedJob.value?.last_payload?.retryable === true,
);

const outputLines = computed(() => {
  const events = detail.value?.events || [];
  return events
    .filter((event) => event.event_type === 'background_job_output')
    .map((event) => {
      const payload = payloadOf(event);
      const stream = payload.stream || 'stdout';
      const text = String(payload.text || '').trimEnd();
      return text ? `[${stream}] ${text}` : '';
    })
    .filter(Boolean)
    .slice(-80)
    .join('\n');
});

const eventRows = computed(() => (detail.value?.events || []).slice(-30).reverse());

function requestHeaders(): HeadersInit {
  return {
    'Content-Type': 'application/json',
    'X-Vango-Project': props.project,
    ...(props.profileKey ? { 'X-Vango-Agent-Profile': props.profileKey } : {}),
  };
}

async function readJson<T>(response: Response): Promise<T> {
  const text = await response.text();
  if (!text) return {} as T;
  return JSON.parse(text) as T;
}

function payloadOf(event: BackgroundJobEvent): Record<string, any> {
  if (event.payload && typeof event.payload === 'object') return event.payload;
  if (!event.payload_json) return {};
  try {
    const parsed = JSON.parse(event.payload_json);
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    return {};
  }
}

function shortId(value?: string) {
  if (!value) return '-';
  if (value.length <= 12) return value;
  return `${value.slice(0, 8)}…${value.slice(-4)}`;
}

function statusLabel(value?: string) {
  const labels: Record<string, string> = {
    cancel_requested: '取消中',
    cancelled: '已取消',
    failed: '失败',
    interrupted: '已中断 / 可重试',
    queued: '排队中',
    running: '运行中',
    succeeded: '已完成',
    timeout: '超时',
  };
  return labels[value || ''] || value || '-';
}

function statusTone(value?: string) {
  if (['queued', 'running', 'cancel_requested'].includes(value || '')) return 'active';
  if (value === 'succeeded') return 'ok';
  if (['failed', 'interrupted', 'timeout'].includes(value || '')) return 'bad';
  if (value === 'cancelled') return 'muted';
  return 'muted';
}

function fmtTime(value?: string) {
  if (!value) return '-';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  });
}

function jobTitle(job: BackgroundJobSummary) {
  return (
    [job.skill, job.entrypoint].filter(Boolean).join(' / ') ||
    job.label ||
    [job.last_payload?.skill, job.last_payload?.entrypoint].filter(Boolean).join(' / ') ||
    job.last_payload?.label ||
    job.agent_profile ||
    'background job'
  );
}

async function loadJobs(selectId = selectedJobId.value) {
  loading.value = true;
  try {
    const params = new URLSearchParams({ limit: '100', project: props.project });
    const response = await props.fetcher(`/v1/background-jobs?${params.toString()}`, {
      headers: requestHeaders(),
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await readJson<{ data?: BackgroundJobSummary[] }>(response);
    jobs.value = data.data || [];
    if (selectId) {
      selectedJobId.value = selectId;
      await loadDetail(selectId);
    } else if (!selectedJobId.value && jobs.value[0]) {
      selectedJobId.value = jobs.value[0].job_id;
      await loadDetail(selectedJobId.value);
    }
  } catch (error) {
    console.error(error);
    message.error('后台任务列表加载失败');
  } finally {
    loading.value = false;
  }
}

async function loadDetail(jobId: string) {
  if (!jobId) return;
  selectedJobId.value = jobId;
  detailLoading.value = true;
  try {
    const params = new URLSearchParams({ project: props.project });
    const response = await props.fetcher(`/v1/background-jobs/${jobId}?${params.toString()}`, {
      headers: requestHeaders(),
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await readJson<{ data?: BackgroundJobSummary }>(response);
    detail.value = data.data || null;
  } catch (error) {
    console.error(error);
    detail.value = null;
    message.error('后台任务详情加载失败');
  } finally {
    detailLoading.value = false;
  }
}

async function cancelJob() {
  const job = selectedJob.value;
  if (!job?.job_id) return;
  try {
    const response = await props.fetcher(`/v1/background-jobs/${job.job_id}/cancel`, {
      method: 'POST',
      headers: requestHeaders(),
    });
    if (!response.ok) {
      const data = await readJson<{ detail?: string }>(response);
      message.warning(data.detail || `取消失败：HTTP ${response.status}`);
      await loadDetail(job.job_id);
      return;
    }
    const data = await readJson<{ data?: BackgroundJobSummary }>(response);
    detail.value = data.data || detail.value;
    message.success('已提交取消');
    await loadJobs(job.job_id);
  } catch (error) {
    console.error(error);
    message.error('取消失败');
  }
}

watch(
  () => props.focusJobId,
  (jobId) => {
    if (jobId) void loadJobs(jobId);
  },
  { immediate: true },
);

onMounted(() => {
  void loadJobs(props.focusJobId || '');
  timer = window.setInterval(() => {
    const status = selectedJob.value?.status;
    if (['queued', 'running', 'cancel_requested'].includes(status || '')) {
      void loadJobs(selectedJobId.value);
    }
  }, 5000);
});

onUnmounted(() => {
  if (timer) window.clearInterval(timer);
});

defineExpose({ loadJobs, loadDetail });
</script>

<template>
  <section class="sa-bg-page">
    <header class="sa-bg-page__head">
      <div>
        <h2>后台任务</h2>
        <p>长脚本、直连取数和报表刷新进度</p>
      </div>
      <div class="sa-bg-page__actions">
        <button type="button" class="sa-bg-btn" :disabled="loading" title="刷新" @click="loadJobs()">
          <IconifyIcon icon="lucide:refresh-cw" />
          <span>刷新</span>
        </button>
        <button type="button" class="sa-bg-btn sa-bg-btn--ghost" @click="emit('close')">
          <IconifyIcon icon="lucide:message-square" />
          <span>返回对话</span>
        </button>
      </div>
    </header>

    <div class="sa-bg-page__body">
      <aside class="sa-bg-list" aria-label="后台任务列表">
        <button
          v-for="job in jobs"
          :key="job.job_id"
          type="button"
          class="sa-bg-list__row"
          :class="{ 'sa-bg-list__row--active': job.job_id === selectedJobId }"
          @click="loadDetail(job.job_id)"
        >
          <span :class="`sa-bg-dot sa-bg-dot--${statusTone(job.status)}`"></span>
          <span class="sa-bg-list__main">
            <span class="sa-bg-list__title">{{ jobTitle(job) }}</span>
            <code>{{ shortId(job.job_id) }}</code>
          </span>
          <span :class="`sa-bg-status sa-bg-status--${statusTone(job.status)}`">
            {{ statusLabel(job.status) }}
          </span>
        </button>
        <div v-if="!loading && jobs.length === 0" class="sa-bg-empty">暂无后台任务</div>
      </aside>

      <main class="sa-bg-detail" aria-live="polite">
        <div v-if="!selectedJob" class="sa-bg-empty sa-bg-empty--detail">
          选择一个后台任务查看详情
        </div>
        <template v-else>
          <div class="sa-bg-detail__top">
            <div>
              <div class="sa-bg-detail__title">
                <span :class="`sa-bg-dot sa-bg-dot--${statusTone(selectedJob.status)}`"></span>
                <strong>{{ jobTitle(selectedJob) }}</strong>
                <span :class="`sa-bg-status sa-bg-status--${statusTone(selectedJob.status)}`">
                  {{ statusLabel(selectedJob.status) }}
                </span>
              </div>
              <code class="sa-bg-detail__id">{{ selectedJob.job_id }}</code>
            </div>
            <div class="sa-bg-detail__actions">
              <button
                type="button"
                class="sa-bg-icon-btn"
                title="RunTrace"
                :disabled="!selectedJob.run_id"
                @click="selectedJob.run_id && emit('openTrace', selectedJob.run_id)"
              >
                <IconifyIcon icon="lucide:git-branch" />
              </button>
              <button
                type="button"
                class="sa-bg-icon-btn"
                title="刷新详情"
                :disabled="detailLoading"
                @click="loadDetail(selectedJob.job_id)"
              >
                <IconifyIcon icon="lucide:refresh-cw" />
              </button>
              <button
                type="button"
                class="sa-bg-icon-btn sa-bg-icon-btn--danger"
                title="取消任务"
                :disabled="!canCancel"
                @click="cancelJob"
              >
                <IconifyIcon icon="lucide:ban" />
              </button>
            </div>
          </div>

          <div v-if="canRetry" class="sa-bg-interrupted" role="status">
            <IconifyIcon icon="lucide:triangle-alert" />
            <span>后台任务已中断，平台已失去对该进程的监督。请返回对话重新发起任务。</span>
            <button type="button" @click="emit('close')">返回对话重试</button>
          </div>

          <dl class="sa-bg-fields">
            <div><dt>项目</dt><dd>{{ selectedJob.project || '-' }}</dd></div>
            <div><dt>Agent</dt><dd>{{ selectedJob.agent_profile || '-' }}</dd></div>
            <div><dt>Run ID</dt><dd><code>{{ selectedJob.run_id || '-' }}</code></dd></div>
            <div><dt>Thread</dt><dd><code>{{ selectedJob.thread_id || '-' }}</code></dd></div>
            <div><dt>PID</dt><dd>{{ selectedJob.pid || '-' }}</dd></div>
            <div><dt>返回码</dt><dd>{{ selectedJob.returncode ?? '-' }}</dd></div>
            <div><dt>开始</dt><dd>{{ fmtTime(selectedJob.started_at) }}</dd></div>
            <div><dt>更新</dt><dd>{{ fmtTime(selectedJob.updated_at) }}</dd></div>
          </dl>

          <section v-if="jobArtifacts.length > 0" class="sa-bg-artifacts">
            <div class="sa-bg-section-title">
              <IconifyIcon icon="lucide:file-down" />
              <span>文件产物</span>
            </div>
            <ArtifactCards
              compact
              :artifacts="jobArtifacts"
              @download="(artifact) => emit('downloadArtifact', artifact)"
            />
          </section>

          <section class="sa-bg-output">
            <div class="sa-bg-section-title">
              <IconifyIcon icon="lucide:terminal" />
              <span>输出尾部</span>
            </div>
            <pre v-if="outputLines" class="sa-bg-pre">{{ outputLines }}</pre>
            <div v-else class="sa-bg-empty">暂无输出</div>
          </section>

          <section class="sa-bg-events">
            <div class="sa-bg-section-title">
              <IconifyIcon icon="lucide:list-tree" />
              <span>最近事件</span>
            </div>
            <div v-if="eventRows.length > 0" class="sa-bg-events__list">
              <div v-for="event in eventRows" :key="`${event.run_id}-${event.seq}`" class="sa-bg-event">
                <span>{{ fmtTime(event.created_at) }}</span>
                <code>{{ event.event_type }}</code>
                <span>#{{ event.seq }}</span>
              </div>
            </div>
            <div v-else class="sa-bg-empty">暂无事件</div>
          </section>
        </template>
      </main>
    </div>
  </section>
</template>

<style scoped>
.sa-bg-page {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  padding: 18px 20px;
  color: hsl(var(--foreground));
  background: hsl(var(--background));
}
.sa-bg-page__head {
  display: flex;
  flex: 0 0 auto;
  gap: 16px;
  align-items: flex-start;
  justify-content: space-between;
  padding-bottom: 16px;
}
.sa-bg-page__head h2 {
  margin: 0;
  font-size: 20px;
  font-weight: 650;
}
.sa-bg-page__head p {
  margin: 4px 0 0;
  font-size: 13px;
  color: hsl(var(--muted-foreground));
}
.sa-bg-page__actions,
.sa-bg-detail__actions {
  display: flex;
  flex: 0 0 auto;
  gap: 8px;
  align-items: center;
}
.sa-bg-btn,
.sa-bg-icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: hsl(var(--foreground));
  cursor: pointer;
  background: hsl(var(--background));
  border: 1px solid hsl(var(--border));
}
.sa-bg-btn {
  gap: 7px;
  height: 32px;
  padding: 0 12px;
  font-size: 13px;
  border-radius: 7px;
}
.sa-bg-btn--ghost {
  color: hsl(var(--muted-foreground));
}
.sa-bg-icon-btn {
  width: 32px;
  height: 32px;
  padding: 0;
  border-radius: 7px;
}
.sa-bg-btn:hover,
.sa-bg-icon-btn:hover {
  color: hsl(var(--primary));
  border-color: hsl(var(--primary));
}
.sa-bg-icon-btn--danger:hover {
  color: hsl(var(--destructive, 0 70% 50%));
  border-color: hsl(var(--destructive, 0 70% 50%) / 0.55);
}
.sa-bg-btn:disabled,
.sa-bg-icon-btn:disabled {
  color: hsl(var(--muted-foreground) / 0.55);
  cursor: not-allowed;
  border-color: hsl(var(--border));
}
.sa-bg-page__body {
  display: grid;
  grid-template-columns: minmax(260px, 340px) minmax(0, 1fr);
  gap: 16px;
  min-height: 0;
}
.sa-bg-list,
.sa-bg-detail {
  min-height: 0;
  overflow: auto;
  border: 1px solid hsl(var(--border));
  border-radius: 8px;
}
.sa-bg-list {
  display: flex;
  flex-direction: column;
  background: hsl(var(--muted) / 0.22);
}
.sa-bg-list__row {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  gap: 10px;
  align-items: center;
  min-height: 58px;
  padding: 10px 12px;
  color: hsl(var(--foreground));
  text-align: left;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-bottom: 1px solid hsl(var(--border));
}
.sa-bg-list__row:hover,
.sa-bg-list__row--active {
  background: hsl(var(--primary) / 0.07);
}
.sa-bg-list__main {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.sa-bg-list__title {
  overflow: hidden;
  font-size: 13px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sa-bg-list code,
.sa-bg-detail code {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  color: hsl(var(--muted-foreground));
}
.sa-bg-status {
  padding: 2px 7px;
  font-size: 12px;
  border-radius: 999px;
}
.sa-bg-status--active {
  color: hsl(var(--primary));
  background: hsl(var(--primary) / 0.12);
}
.sa-bg-status--ok {
  color: hsl(150 55% 30%);
  background: hsl(150 60% 45% / 0.12);
}
.sa-bg-status--bad {
  color: hsl(var(--destructive, 0 70% 50%));
  background: hsl(var(--destructive, 0 70% 50%) / 0.1);
}
.sa-bg-status--muted {
  color: hsl(var(--muted-foreground));
  background: hsl(var(--muted));
}
.sa-bg-dot {
  width: 9px;
  height: 9px;
  border-radius: 999px;
}
.sa-bg-dot--active {
  background: hsl(var(--primary));
}
.sa-bg-dot--ok {
  background: hsl(150 55% 38%);
}
.sa-bg-dot--bad {
  background: hsl(var(--destructive, 0 70% 50%));
}
.sa-bg-dot--muted {
  background: hsl(var(--muted-foreground));
}
.sa-bg-interrupted {
  display: flex;
  gap: 9px;
  align-items: center;
  padding: 9px 11px;
  margin: 0 0 14px;
  font-size: 13px;
  color: hsl(var(--destructive, 0 70% 42%));
  background: hsl(var(--destructive, 0 70% 50%) / 0.08);
  border: 1px solid hsl(var(--destructive, 0 70% 50%) / 0.28);
  border-radius: 8px;
}
.sa-bg-interrupted span {
  flex: 1;
  min-width: 0;
}
.sa-bg-interrupted button {
  flex: 0 0 auto;
  height: 28px;
  padding: 0 10px;
  color: hsl(var(--destructive, 0 70% 42%));
  cursor: pointer;
  background: hsl(var(--background));
  border: 1px solid hsl(var(--destructive, 0 70% 50%) / 0.35);
  border-radius: 7px;
}
.sa-bg-interrupted button:hover {
  background: hsl(var(--destructive, 0 70% 50%) / 0.12);
}
.sa-bg-detail {
  padding: 16px;
  background: hsl(var(--background));
}
.sa-bg-detail__top {
  display: flex;
  gap: 16px;
  align-items: flex-start;
  justify-content: space-between;
  margin-bottom: 14px;
}
.sa-bg-detail__title {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}
.sa-bg-detail__id {
  display: block;
  margin-top: 5px;
  overflow-wrap: anywhere;
}
.sa-bg-fields {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  margin: 0 0 16px;
}
.sa-bg-fields div {
  min-width: 0;
  padding: 8px 10px;
  background: hsl(var(--muted) / 0.35);
  border-radius: 7px;
}
.sa-bg-fields dt {
  margin-bottom: 4px;
  font-size: 12px;
  color: hsl(var(--muted-foreground));
}
.sa-bg-fields dd {
  min-width: 0;
  margin: 0;
  overflow: hidden;
  font-size: 13px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sa-bg-section-title {
  display: flex;
  gap: 7px;
  align-items: center;
  margin: 14px 0 8px;
  font-size: 13px;
  font-weight: 650;
}
.sa-bg-pre {
  max-height: 360px;
  padding: 12px;
  margin: 0;
  overflow: auto;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12px;
  line-height: 1.55;
  color: hsl(var(--foreground));
  white-space: pre-wrap;
  background: hsl(var(--muted) / 0.35);
  border: 1px solid hsl(var(--border));
  border-radius: 8px;
}
.sa-bg-events__list {
  border: 1px solid hsl(var(--border));
  border-radius: 8px;
}
.sa-bg-event {
  display: grid;
  grid-template-columns: 130px minmax(0, 1fr) 56px;
  gap: 8px;
  align-items: center;
  padding: 7px 10px;
  font-size: 12px;
  border-bottom: 1px solid hsl(var(--border));
}
.sa-bg-event:last-child {
  border-bottom: 0;
}
.sa-bg-event code {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sa-bg-empty {
  padding: 18px;
  font-size: 13px;
  color: hsl(var(--muted-foreground));
}
.sa-bg-empty--detail {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 100%;
}
@media (max-width: 900px) {
  .sa-bg-page__body {
    grid-template-columns: 1fr;
  }
  .sa-bg-list {
    max-height: 260px;
  }
  .sa-bg-fields {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 640px) {
  .sa-bg-page {
    padding: 14px 12px;
  }
  .sa-bg-page__head,
  .sa-bg-detail__top {
    flex-direction: column;
  }
  .sa-bg-fields {
    grid-template-columns: 1fr;
  }
}
</style>
