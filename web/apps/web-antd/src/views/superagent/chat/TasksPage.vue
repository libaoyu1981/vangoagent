<script setup lang="ts">
import type { TaskTemplate } from './config';

import { computed, onMounted, reactive, ref, watch } from 'vue';

import { IconifyIcon } from '@vben/icons';

import {
  Button,
  Input,
  InputNumber,
  message,
  Popconfirm,
  Select,
  Switch,
  Textarea,
} from 'ant-design-vue';

import { TASK_TEMPLATES } from './config';
import { fmtTime } from './message';

type Fetcher = (url: string, opts?: RequestInit) => Promise<Response>;

interface TaskView {
  job_id: string;
  name: string;
  enabled: boolean;
  status: string;
  next_run_at: null | string;
  consecutive_failures: number;
  prompt_template: string;
  schedule: {
    every_seconds?: number;
    expr?: string;
    kind: string;
    run_at?: string;
    tz?: string;
  };
  delivery: { conversation?: boolean; im_channel_id?: string; im_chat_id?: string };
  jitter_seconds: number;
  timeout_seconds: number;
  conversation_id: null | string;
  last_run: null | {
    error: string;
    finished_at: null | string;
    run_id: string;
    started_at: string;
    status: string;
  };
}

interface TaskTile {
  icon: string;
  name: string;
  prompt: string;
  schedule: TaskTemplate['schedule'];
  subtitle: string;
  tint: 'blue' | 'green' | 'orange' | 'purple';
  title: string;
}

const props = defineProps<{
  fetcher: Fetcher;
  profileKey: string;
  project: string;
}>();

const emit = defineEmits<{
  openConversation: [convId: string, title: string];
}>();

const TZ = 'Asia/Shanghai';
const WEEKDAYS = [
  { label: '一', value: 1 },
  { label: '二', value: 2 },
  { label: '三', value: 3 },
  { label: '四', value: 4 },
  { label: '五', value: 5 },
  { label: '六', value: 6 },
  { label: '日', value: 0 },
];

const fallbackTiles: TaskTile[] = [
  {
    icon: 'lucide:clipboard-list',
    name: '每日总结',
    prompt: '汇总今日对话和工作内容，提炼关键结论、待办事项和需要跟进的问题，用 Markdown 输出。',
    schedule: { kind: 'cron', expr: '0 18 * * *', tz: TZ },
    subtitle: '汇总今日对话和工作内容',
    tint: 'blue',
    title: '每日总结',
  },
  {
    icon: 'lucide:newspaper',
    name: '每日资讯',
    prompt: '生成今日行业资讯简报，按重要程度排序，给出摘要、影响判断和后续关注点。',
    schedule: { kind: 'cron', expr: '0 9 * * *', tz: TZ },
    subtitle: '每日资讯简报',
    tint: 'green',
    title: '每日资讯',
  },
  {
    icon: 'lucide:sparkles',
    name: '内容热点',
    prompt: '分析今日内容热点，提炼热门主题、传播原因和可借鉴的内容角度。',
    schedule: { kind: 'cron', expr: '0 10 * * *', tz: TZ },
    subtitle: '自媒体热点分析',
    tint: 'orange',
    title: '内容热点',
  },
  {
    icon: 'lucide:radar',
    name: '竞品追踪',
    prompt: '追踪重点竞品动态，整理产品、市场、招投标、公开资讯等变化，并给出风险和机会判断。',
    schedule: { kind: 'cron', expr: '0 9 * * 1-5', tz: TZ },
    subtitle: '竞品动态追踪',
    tint: 'purple',
    title: '竞品追踪',
  },
  {
    icon: 'lucide:layers',
    name: '行业舆情',
    prompt: '分析全网行业舆情，整理热点事件、情绪变化、关键主体和应对建议。',
    schedule: { kind: 'cron', expr: '0 19 * * *', tz: TZ },
    subtitle: '全网行业舆情分析',
    tint: 'blue',
    title: '行业舆情',
  },
  {
    icon: 'lucide:alarm-clock-check',
    name: '办公健康提醒',
    prompt: '生成办公健康提醒，包含久坐、饮水、休息和当天工作节奏建议，语气简洁。',
    schedule: { kind: 'cron', expr: '0 16 * * 1-5', tz: TZ },
    subtitle: '每日办公健康提醒',
    tint: 'green',
    title: '办公健康提醒',
  },
];

async function req(path: string, opts: RequestInit = {}) {
  try {
    const r = await props.fetcher(`/v1${path}`, {
      ...opts,
      headers: {
        'Content-Type': 'application/json',
        'X-Vango-Project': props.project,
        ...(props.profileKey ? { 'X-Vango-Agent-Profile': props.profileKey } : {}),
        ...opts.headers,
      },
    });
    const body = await r.json().catch(() => ({}));
    if (!r.ok) return { ok: false, detail: String(body?.detail || `HTTP ${r.status}`) };
    return { ok: true, data: body?.data };
  } catch {
    return { ok: false, detail: '网络错误，请重试' };
  }
}

const tasks = ref<TaskView[]>([]);
const loading = ref(false);
const mode = ref<'form' | 'list'>('list');
const tab = ref<'calendar' | 'list'>('list');
const editingId = ref('');

const form = reactive({
  name: '',
  prompt: '',
  freq: 'daily' as 'daily' | 'interval' | 'monthly' | 'once' | 'weekly',
  time: '09:00',
  weekdays: [1] as number[],
  monthDay: 1,
  onceAt: '',
  intervalMinutes: 60,
  jitterMinutes: 0,
  timeoutSeconds: 120,
  imChannelId: '',
  imChatId: '',
});
const rawSchedule = ref<null | TaskView['schedule']>(null);
const advancedOpen = ref(false);
const saving = ref(false);

const FREQS = [
  { key: 'daily', label: '每天' },
  { key: 'weekly', label: '每周' },
  { key: 'monthly', label: '每月' },
  { key: 'once', label: '单次' },
  { key: 'interval', label: '固定间隔' },
] as const;

const templates = computed<TaskTemplate[]>(() => TASK_TEMPLATES[props.project] ?? []);
const templateTiles = computed<TaskTile[]>(() => {
  const projectTiles = templates.value.map((tpl, index) => ({
    icon: ['lucide:file-text', 'lucide:calendar-clock', 'lucide:bar-chart-3'][index % 3]!,
    name: tpl.name,
    prompt: tpl.prompt,
    schedule: tpl.schedule,
    subtitle: tpl.prompt.slice(0, 18),
    tint: ['blue', 'green', 'orange', 'purple'][index % 4] as TaskTile['tint'],
    title: tpl.title,
  }));
  const seen = new Set(projectTiles.map((item) => item.title));
  return [
    ...projectTiles,
    ...fallbackTiles.filter((item) => !seen.has(item.title)),
  ].slice(0, 6);
});

const recentRuns = computed(() => tasks.value.filter((item) => item.last_run).length);
const recentSucceeded = computed(
  () => tasks.value.filter((item) => item.last_run?.status === 'succeeded').length,
);
const successRate = computed(() => {
  if (recentRuns.value === 0) return '--';
  return `${Math.round((recentSucceeded.value / recentRuns.value) * 100)}%`;
});

onMounted(refresh);
watch(
  () => props.project,
  () => {
    mode.value = 'list';
    refresh();
  },
);

async function refresh() {
  loading.value = true;
  const r = await req('/tasks');
  loading.value = false;
  if (r.ok) tasks.value = r.data || [];
  else message.error(r.detail || '加载失败');
}

function resetForm() {
  Object.assign(form, {
    name: '',
    prompt: '',
    freq: 'daily',
    time: '09:00',
    weekdays: [1],
    monthDay: 1,
    onceAt: '',
    intervalMinutes: 60,
    jitterMinutes: 0,
    timeoutSeconds: 120,
    imChannelId: '',
    imChatId: '',
  });
  rawSchedule.value = null;
  advancedOpen.value = false;
}

function startCreate(tile?: TaskTile) {
  resetForm();
  editingId.value = '';
  if (tile) {
    form.name = tile.name;
    form.prompt = tile.prompt;
    applyScheduleToForm(tile.schedule as TaskView['schedule']);
  }
  mode.value = 'form';
}

function applyScheduleToForm(schedule: TaskView['schedule']) {
  rawSchedule.value = null;
  const expr = String(schedule.expr || '');
  let m: null | RegExpMatchArray;
  if (schedule.kind === 'cron' && (m = expr.match(/^(\d+) (\d+) \* \* \*$/))) {
    form.freq = 'daily';
    form.time = `${m[2]!.padStart(2, '0')}:${m[1]!.padStart(2, '0')}`;
  } else if (schedule.kind === 'cron' && (m = expr.match(/^(\d+) (\d+) \* \* ([\d,\-]+)$/))) {
    form.freq = 'weekly';
    form.time = `${m[2]!.padStart(2, '0')}:${m[1]!.padStart(2, '0')}`;
    form.weekdays = expandWeekdays(m[3]!);
  } else if (schedule.kind === 'cron' && (m = expr.match(/^(\d+) (\d+) (\d+) \* \*$/))) {
    form.freq = 'monthly';
    form.time = `${m[2]!.padStart(2, '0')}:${m[1]!.padStart(2, '0')}`;
    form.monthDay = Number(m[3]);
  } else if (schedule.kind === 'once') {
    form.freq = 'once';
    const d = new Date(String(schedule.run_at || ''));
    const pad = (n: number) => String(n).padStart(2, '0');
    form.onceAt = Number.isNaN(d.getTime())
      ? ''
      : `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  } else if (schedule.kind === 'interval') {
    form.freq = 'interval';
    form.intervalMinutes = Math.max(1, Math.round(Number(schedule.every_seconds || 3600) / 60));
  } else if (schedule.kind === 'cron') {
    rawSchedule.value = { ...schedule };
  }
}

function expandWeekdays(raw: string) {
  const days = new Set<number>();
  for (const part of raw.split(',')) {
    const range = part.split('-').map(Number);
    if (range.length === 2 && !Number.isNaN(range[0]) && !Number.isNaN(range[1])) {
      for (let day = range[0]!; day <= range[1]!; day += 1) days.add(day);
    } else {
      const day = Number(part);
      if (!Number.isNaN(day)) days.add(day);
    }
  }
  return [...days];
}

function startEdit(t: TaskView) {
  resetForm();
  editingId.value = t.job_id;
  form.name = t.name;
  form.prompt = t.prompt_template;
  form.jitterMinutes = Math.round((t.jitter_seconds || 0) / 60);
  form.timeoutSeconds = t.timeout_seconds || 120;
  form.imChannelId = t.delivery?.im_channel_id || '';
  form.imChatId = t.delivery?.im_chat_id || '';
  advancedOpen.value = !!(form.jitterMinutes || form.imChannelId || form.imChatId);
  applyScheduleToForm(t.schedule);
  mode.value = 'form';
}

function scheduleInvalidReason() {
  if (rawSchedule.value) return null;
  if (['daily', 'monthly', 'weekly'].includes(form.freq) && !/^\d{1,2}:\d{2}$/.test(form.time))
    return '请选择执行时间';
  if (form.freq === 'weekly' && form.weekdays.length === 0) return '请选择星期';
  if (form.freq === 'monthly' && !form.monthDay) return '请选择每月日期';
  if (form.freq === 'once' && !form.onceAt) return '请选择执行时间';
  if (form.freq === 'interval' && !form.intervalMinutes) return '请填写间隔分钟数';
  return null;
}

function compileSchedule(): Record<string, any> {
  if (rawSchedule.value) return { ...rawSchedule.value };
  const [h, m] = form.time.split(':').map(Number);
  if (form.freq === 'daily') return { kind: 'cron', expr: `${m} ${h} * * *`, tz: TZ };
  if (form.freq === 'weekly') {
    const days = [...form.weekdays].sort((a, b) => a - b).join(',');
    return { kind: 'cron', expr: `${m} ${h} * * ${days}`, tz: TZ };
  }
  if (form.freq === 'monthly') return { kind: 'cron', expr: `${m} ${h} ${form.monthDay} * *`, tz: TZ };
  if (form.freq === 'once') return { kind: 'once', run_at: new Date(form.onceAt).toISOString() };
  return { kind: 'interval', every_seconds: Math.max(1, form.intervalMinutes || 60) * 60 };
}

function scheduleHuman(t: TaskView | { schedule: TaskView['schedule'] }) {
  const s = t.schedule || ({} as TaskView['schedule']);
  const expr = String(s.expr || '');
  let m: null | RegExpMatchArray;
  if (s.kind === 'cron' && (m = expr.match(/^(\d+) (\d+) \* \* \*$/)))
    return `每天 ${m[2]!.padStart(2, '0')}:${m[1]!.padStart(2, '0')}`;
  if (s.kind === 'cron' && (m = expr.match(/^(\d+) (\d+) \* \* ([\d,\-]+)$/))) {
    const days = expandWeekdays(m[3]!)
      .map((d) => WEEKDAYS.find((w) => w.value === Number(d))?.label ?? d)
      .join('、');
    return `每周${days} ${m[2]!.padStart(2, '0')}:${m[1]!.padStart(2, '0')}`;
  }
  if (s.kind === 'cron' && (m = expr.match(/^(\d+) (\d+) (\d+) \* \*$/)))
    return `每月 ${m[3]} 日 ${m[2]!.padStart(2, '0')}:${m[1]!.padStart(2, '0')}`;
  if (s.kind === 'once') return `单次 ${fmtTime(s.run_at)}`;
  if (s.kind === 'interval') return `每 ${Math.round(Number(s.every_seconds || 0) / 60)} 分钟`;
  return s.kind === 'cron' ? `cron ${expr}` : s.kind;
}

function lastStatusText(t: TaskView) {
  if (!t.last_run) return '未执行';
  if (t.last_run.status === 'succeeded') return '成功';
  if (t.last_run.status === 'running') return '执行中';
  return '失败';
}

function statusClass(t: TaskView) {
  if (!t.last_run) return 'stp-status--idle';
  if (t.last_run.status === 'succeeded') return 'stp-status--ok';
  if (t.last_run.status === 'running') return 'stp-status--run';
  return 'stp-status--err';
}

async function save() {
  const name = form.name.trim();
  const prompt = form.prompt.trim();
  if (!name) return message.warning('请填写任务名称');
  if (!prompt) return message.warning('请填写提示词');
  const invalid = scheduleInvalidReason();
  if (invalid) return message.warning(invalid);
  const payload: Record<string, any> = {
    name,
    prompt_template: prompt,
    schedule: compileSchedule(),
    delivery: {
      conversation: true,
      ...(form.imChannelId ? { im_channel_id: form.imChannelId.trim() } : {}),
      ...(form.imChatId ? { im_chat_id: form.imChatId.trim() } : {}),
    },
    jitter_seconds: Math.max(0, form.jitterMinutes || 0) * 60,
    timeout_seconds: form.timeoutSeconds || 120,
    ...(props.profileKey ? { profile_key: props.profileKey } : {}),
  };
  saving.value = true;
  const r = editingId.value
    ? await req(`/tasks/${editingId.value}`, { method: 'PATCH', body: JSON.stringify(payload) })
    : await req('/tasks', { method: 'POST', body: JSON.stringify(payload) });
  saving.value = false;
  if (!r.ok) {
    const map: Record<string, string> = {
      invalid_cron_expr: 'cron 表达式无效',
      job_running: '任务正在执行中，稍后再改',
      once_run_at_past: '执行时间已过，请选择将来的时间',
      task_limit_reached: '任务数量已达上限',
      task_name_exists: '同名任务已存在',
    };
    const key = Object.keys(map).find((k) => (r.detail || '').includes(k));
    return message.error(key ? map[key]! : r.detail || '保存失败');
  }
  message.success(editingId.value ? '已保存' : '任务已创建并启用');
  mode.value = 'list';
  refresh();
}

async function toggle(t: TaskView, enabled: boolean) {
  const r = await req(`/tasks/${t.job_id}`, { method: 'PATCH', body: JSON.stringify({ enabled }) });
  if (!r.ok) message.error(r.detail || '操作失败');
  refresh();
}

async function runNow(t: TaskView) {
  message.loading({ content: '正在执行...', key: `run-${t.job_id}`, duration: 0 });
  const r = await req(`/tasks/${t.job_id}/run`, { method: 'POST' });
  message.destroy(`run-${t.job_id}`);
  if (!r.ok) {
    message.error(r.detail?.includes('job_already_running') ? '任务正在执行中' : r.detail || '触发失败');
  } else if (r.data?.status === 'succeeded') {
    message.success('执行完成，点击任务名查看结果');
  } else {
    message.error(`执行失败：${r.data?.error || '未知错误'}`);
  }
  refresh();
}

async function remove(t: TaskView) {
  const r = await req(`/tasks/${t.job_id}`, { method: 'DELETE' });
  if (!r.ok) message.error(r.detail || '删除失败');
  refresh();
}

function openResult(t: TaskView) {
  if (!t.conversation_id || !t.last_run) {
    message.info('任务还没运行过，执行后可查看结果会话');
    return;
  }
  emit('openConversation', t.conversation_id, t.name);
}
</script>

<template>
  <section class="stp">
    <header class="stp__header">
      <div class="stp__title-block">
        <div class="stp__title-row">
          <h1>定时任务</h1>
          <div class="stp__tabs" role="tablist" aria-label="定时任务视图">
            <button
              type="button"
              :class="{ 'stp__tab--active': tab === 'list' }"
              @click="tab = 'list'"
            >
              列表
            </button>
            <button
              type="button"
              :class="{ 'stp__tab--active': tab === 'calendar' }"
              @click="tab = 'calendar'"
            >
              日历
            </button>
          </div>
        </div>
      </div>
      <button type="button" class="stp__create" @click="startCreate()">
        <IconifyIcon icon="lucide:plus" />
        创建定时任务
      </button>
    </header>

    <template v-if="mode === 'list'">
      <div class="stp__templates">
        <button
          v-for="tile in templateTiles"
          :key="tile.title"
          type="button"
          class="stp__tile"
          :class="[`stp__tile--${tile.tint}`]"
          @click="startCreate(tile)"
        >
          <span class="stp__tile-icon">
            <IconifyIcon :icon="tile.icon" />
          </span>
          <span class="stp__tile-copy">
            <span class="stp__tile-title">{{ tile.title }}</span>
            <span class="stp__tile-sub">{{ tile.subtitle }}</span>
          </span>
          <span class="stp__tile-create">创建 <IconifyIcon icon="lucide:chevron-right" /></span>
        </button>
      </div>

      <div class="stp__summary">
        <span>近 7 日：</span>
        <span>Token 消耗 <b>0</b></span>
        <i></i>
        <span>成功率 <b>{{ successRate }}</b></span>
        <i></i>
        <span>执行次数 <b>{{ recentRuns }}</b></span>
      </div>

      <div v-if="tab === 'list'" class="stp__table-wrap">
        <table class="stp__table">
          <thead>
            <tr>
              <th>任务</th>
              <th>上次执行</th>
              <th>执行周期</th>
              <th>上次执行状态</th>
              <th>执行 Agent</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="loading">
              <td colspan="6" class="stp__empty">加载中...</td>
            </tr>
            <tr v-else-if="tasks.length === 0">
              <td colspan="6" class="stp__empty">暂无定时任务，从上方模板或右上角创建</td>
            </tr>
            <tr v-for="task in tasks" v-else :key="task.job_id">
              <td>
                <button type="button" class="stp__task-name" @click="openResult(task)">
                  {{ task.name }}
                </button>
              </td>
              <td>{{ task.last_run?.started_at ? fmtTime(task.last_run.started_at) : '--' }}</td>
              <td>{{ scheduleHuman(task) }}</td>
              <td>
                <span class="stp-status" :class="statusClass(task)">
                  {{ lastStatusText(task) }}
                </span>
                <span v-if="task.consecutive_failures > 0" class="stp__fail">
                  连续失败 {{ task.consecutive_failures }}
                </span>
              </td>
              <td>
                <span class="stp__agent">
                  <IconifyIcon icon="lucide:bot" />
                  VangoAgent 智能助手
                </span>
              </td>
              <td>
                <div class="stp__actions">
                  <Switch :checked="task.enabled" @change="(v: any) => toggle(task, !!v)" />
                  <button type="button" class="stp__icon-btn" title="立即运行" @click="runNow(task)">
                    <IconifyIcon icon="lucide:play" />
                  </button>
                  <button type="button" class="stp__icon-btn" title="编辑" @click="startEdit(task)">
                    <IconifyIcon icon="lucide:pencil" />
                  </button>
                  <Popconfirm
                    title="删除该任务？历史结果会话会保留。"
                    ok-text="删除"
                    cancel-text="取消"
                    @confirm="remove(task)"
                  >
                    <button type="button" class="stp__icon-btn stp__icon-btn--danger" title="删除">
                      <IconifyIcon icon="lucide:trash-2" />
                    </button>
                  </Popconfirm>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-else class="stp-calendar">
        <div v-for="day in WEEKDAYS" :key="day.value" class="stp-calendar__day">
          <span>{{ day.label }}</span>
          <button
            v-for="task in tasks.filter((item) => scheduleHuman(item).includes(`周${day.label}`))"
            :key="task.job_id"
            type="button"
            @click="openResult(task)"
          >
            {{ task.name }}
          </button>
        </div>
      </div>
    </template>

    <div v-else class="stp-form">
      <div class="stp-form__head">
        <button type="button" class="stp__back" @click="mode = 'list'">
          <IconifyIcon icon="lucide:arrow-left" />
          返回列表
        </button>
        <h2>{{ editingId ? '编辑定时任务' : '创建定时任务' }}</h2>
      </div>

      <div class="stp-form__grid">
        <label>
          <span>名称 <i>*</i></span>
          <Input v-model:value="form.name" :maxlength="60" placeholder="如：每日总结" />
        </label>
        <label class="stp-form__wide">
          <span>提示词 <i>*</i></span>
          <Textarea
            v-model:value="form.prompt"
            :maxlength="4000"
            :auto-size="{ minRows: 6, maxRows: 12 }"
            placeholder="任务执行时发给当前 Agent 的完整指令"
            show-count
          />
        </label>

        <label>
          <span>执行频率 <i>*</i></span>
          <Select
            v-model:value="form.freq"
            :options="FREQS.map((f) => ({ label: f.label, value: f.key }))"
          />
        </label>
        <label v-if="['daily', 'monthly', 'weekly'].includes(form.freq)">
          <span>执行时间 <i>*</i></span>
          <Input v-model:value="form.time" type="time" />
        </label>
        <label v-if="form.freq === 'monthly'">
          <span>每月日期 <i>*</i></span>
          <InputNumber v-model:value="form.monthDay" :min="1" :max="28" style="width: 100%" />
        </label>
        <label v-if="form.freq === 'once'">
          <span>执行时间 <i>*</i></span>
          <Input v-model:value="form.onceAt" type="datetime-local" />
        </label>
        <label v-if="form.freq === 'interval'">
          <span>间隔分钟 <i>*</i></span>
          <InputNumber v-model:value="form.intervalMinutes" :min="5" :max="43200" style="width: 100%" />
        </label>
      </div>

      <div v-if="form.freq === 'weekly'" class="stp-form__weekdays">
        <button
          v-for="w in WEEKDAYS"
          :key="w.value"
          type="button"
          class="stp__chip"
          :class="{ 'stp__chip--active': form.weekdays.includes(w.value) }"
          @click="
            form.weekdays = form.weekdays.includes(w.value)
              ? form.weekdays.filter((d) => d !== w.value)
              : [...form.weekdays, w.value]
          "
        >
          {{ w.label }}
        </button>
      </div>

      <button type="button" class="stp-form__advanced" @click="advancedOpen = !advancedOpen">
        高级设置 {{ advancedOpen ? '收起' : '展开' }}
      </button>
      <div v-if="advancedOpen" class="stp-form__grid">
        <label>
          <span>抖动（分钟）</span>
          <InputNumber v-model:value="form.jitterMinutes" :min="0" :max="60" style="width: 100%" />
        </label>
        <label>
          <span>超时（秒）</span>
          <InputNumber v-model:value="form.timeoutSeconds" :min="30" :max="300" style="width: 100%" />
        </label>
        <label>
          <span>飞书渠道 ID</span>
          <Input v-model:value="form.imChannelId" placeholder="ch_..." />
        </label>
        <label>
          <span>群 chat_id</span>
          <Input v-model:value="form.imChatId" placeholder="留空使用渠道默认" />
        </label>
      </div>

      <div class="stp-form__actions">
        <Button @click="mode = 'list'">取消</Button>
        <Button type="primary" :loading="saving" @click="save">
          {{ editingId ? '保存' : '创建并启用' }}
        </Button>
      </div>
    </div>
  </section>
</template>

<style scoped>
.stp {
  display: flex;
  flex: 1;
  min-width: 0;
  min-height: 0;
  flex-direction: column;
  padding: 42px 48px 36px;
  overflow-y: auto;
  color: hsl(var(--foreground));
}

.stp__header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 24px;
  margin-bottom: 28px;
}

.stp__title-row {
  display: flex;
  align-items: center;
  gap: 18px;
}

.stp__title-row h1 {
  margin: 0;
  font-size: 28px;
  font-weight: 650;
  line-height: 1.2;
}

.stp__tabs {
  display: inline-flex;
  padding: 4px;
  background: hsl(var(--foreground) / 0.04);
  border-radius: 8px;
}

.stp__tabs button {
  min-width: 56px;
  height: 32px;
  padding: 0 14px;
  font-size: 14px;
  color: hsl(var(--foreground) / 0.62);
  cursor: pointer;
  background: transparent;
  border: none;
  border-radius: 6px;
}

.stp__tabs .stp__tab--active {
  color: hsl(var(--foreground));
  background: hsl(var(--background));
  box-shadow: 0 1px 4px hsl(0 0% 0% / 0.05);
}

.stp__create {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  height: 40px;
  padding: 0 18px;
  font-size: 14px;
  font-weight: 600;
  line-height: 1;
  color: hsl(var(--background));
  cursor: pointer;
  background: hsl(var(--foreground));
  border: 1px solid transparent;
  border-radius: 8px;
  box-shadow: none;
}

.stp__templates {
  display: grid;
  grid-template-columns: repeat(3, minmax(220px, 1fr));
  gap: 16px;
  margin-bottom: 24px;
}

.stp__tile {
  display: grid;
  grid-template-columns: 40px minmax(0, 1fr) auto;
  align-items: center;
  gap: 14px;
  min-height: 68px;
  padding: 14px 16px;
  text-align: left;
  cursor: pointer;
  background: transparent;
  border: 1px solid hsl(var(--foreground) / 0.08);
  border-radius: 8px;
}

.stp__tile:hover {
  background: hsl(var(--foreground) / 0.025);
}

.stp__tile-icon {
  display: grid;
  width: 40px;
  height: 40px;
  place-items: center;
  font-size: 20px;
  border-radius: 10px;
}

.stp__tile--blue .stp__tile-icon { background: hsl(226 82% 96%); color: hsl(222 42% 42%); }
.stp__tile--green .stp__tile-icon { background: hsl(150 42% 94%); color: hsl(154 30% 35%); }
.stp__tile--orange .stp__tile-icon { background: hsl(26 88% 95%); color: hsl(25 54% 42%); }
.stp__tile--purple .stp__tile-icon { background: hsl(282 72% 96%); color: hsl(272 42% 44%); }

.stp__tile-copy {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 10px;
}

.stp__tile-title {
  overflow: hidden;
  font-size: 16px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.stp__tile-sub {
  overflow: hidden;
  font-size: 13px;
  color: hsl(var(--foreground) / 0.46);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.stp__tile-create {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  font-size: 14px;
  color: hsl(var(--foreground) / 0.72);
  opacity: 0.72;
}

.stp__tile:hover .stp__tile-create {
  opacity: 1;
}

.stp__summary {
  display: flex;
  justify-content: flex-end;
  gap: 16px;
  margin-bottom: 12px;
  font-size: 14px;
  color: hsl(var(--foreground) / 0.48);
}

.stp__summary i {
  width: 1px;
  height: 16px;
  background: hsl(var(--foreground) / 0.12);
}

.stp__table-wrap {
  overflow: hidden;
  border: 1px solid hsl(var(--foreground) / 0.1);
  border-radius: 8px;
}

.stp__table {
  width: 100%;
  border-collapse: collapse;
  background: hsl(var(--background));
}

.stp__table th,
.stp__table td {
  height: 58px;
  padding: 0 18px;
  font-size: 14px;
  text-align: left;
  border-bottom: 1px solid hsl(var(--foreground) / 0.08);
}

.stp__table th {
  height: 46px;
  color: hsl(var(--foreground) / 0.58);
  font-weight: 600;
}

.stp__table tbody tr:last-child td {
  border-bottom: none;
}

.stp__task-name {
  padding: 0;
  font-size: 14px;
  font-weight: 600;
  color: hsl(var(--foreground));
  cursor: pointer;
  background: transparent;
  border: none;
}

.stp__task-name:hover {
  text-decoration: underline;
}

.stp-status {
  display: inline-flex;
  align-items: center;
  height: 28px;
  padding: 0 10px;
  color: hsl(var(--foreground) / 0.62);
  background: hsl(var(--foreground) / 0.04);
  border: 1px solid hsl(var(--foreground) / 0.09);
  border-radius: 6px;
}

.stp-status--ok { color: hsl(142 45% 34%); background: hsl(140 44% 95%); }
.stp-status--run { color: hsl(38 66% 36%); background: hsl(38 90% 95%); }
.stp-status--err { color: hsl(0 58% 44%); background: hsl(0 76% 96%); }

.stp__fail {
  margin-left: 8px;
  color: hsl(var(--destructive, 0 70% 50%));
}

.stp__agent {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.stp__actions {
  display: inline-flex;
  align-items: center;
  gap: 16px;
}

.stp__icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  font-size: 18px;
  color: hsl(var(--foreground) / 0.72);
  cursor: pointer;
  background: transparent;
  border: none;
  border-radius: 6px;
}

.stp__icon-btn:hover {
  background: hsl(var(--foreground) / 0.06);
}

.stp__icon-btn--danger:hover {
  color: hsl(var(--destructive, 0 70% 50%));
}

.stp__empty {
  height: 120px;
  color: hsl(var(--foreground) / 0.45);
  text-align: center;
}

.stp-calendar {
  display: grid;
  grid-template-columns: repeat(7, 1fr);
  gap: 12px;
}

.stp-calendar__day {
  min-height: 220px;
  padding: 14px;
  background: hsl(var(--foreground) / 0.025);
  border: 1px solid hsl(var(--foreground) / 0.08);
  border-radius: 12px;
}

.stp-calendar__day > span {
  display: block;
  margin-bottom: 12px;
  font-weight: 600;
}

.stp-calendar__day button {
  display: block;
  width: 100%;
  padding: 8px;
  margin-bottom: 8px;
  text-align: left;
  cursor: pointer;
  background: hsl(var(--background));
  border: 1px solid hsl(var(--foreground) / 0.08);
  border-radius: 8px;
}

.stp-form {
  max-width: 980px;
}

.stp-form__head {
  display: flex;
  align-items: center;
  gap: 22px;
  margin-bottom: 30px;
}

.stp-form__head h2 {
  margin: 0;
  font-size: 26px;
  font-weight: 500;
}

.stp__back {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 0;
  color: hsl(var(--foreground) / 0.62);
  cursor: pointer;
  background: transparent;
  border: none;
}

.stp-form__grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 18px;
}

.stp-form__wide {
  grid-column: 1 / -1;
}

.stp-form label {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 8px;
}

.stp-form label > span {
  font-size: 13px;
  color: hsl(var(--foreground) / 0.55);
}

.stp-form label i {
  font-style: normal;
  color: hsl(var(--destructive, 0 70% 50%));
}

.stp-form__weekdays {
  display: flex;
  gap: 8px;
  margin-top: 14px;
}

.stp__chip {
  min-width: 34px;
  height: 32px;
  cursor: pointer;
  background: hsl(var(--foreground) / 0.04);
  border: 1px solid transparent;
  border-radius: 999px;
}

.stp__chip--active {
  color: hsl(var(--background));
  background: hsl(var(--foreground));
}

.stp-form__advanced {
  padding: 0;
  margin: 20px 0 14px;
  color: hsl(var(--foreground) / 0.62);
  cursor: pointer;
  background: transparent;
  border: none;
}

.stp-form__actions {
  display: flex;
  justify-content: flex-end;
  gap: 12px;
  margin-top: 28px;
}

@media (max-width: 1100px) {
  .stp {
    padding: 34px 24px 28px;
  }

  .stp__templates {
    grid-template-columns: repeat(2, minmax(220px, 1fr));
    gap: 20px;
  }

  .stp__table {
    min-width: 960px;
  }

  .stp__table-wrap {
    overflow-x: auto;
  }
}

@media (max-width: 640px) {
  .stp {
    padding: 22px 12px;
  }

  .stp__header {
    align-items: flex-start;
    flex-direction: column;
    gap: 16px;
  }

  .stp__templates,
  .stp-form__grid,
  .stp-calendar {
    grid-template-columns: 1fr;
  }
}
</style>
