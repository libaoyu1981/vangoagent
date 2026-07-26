<script setup lang="ts">
// 定时任务抽屉（对标 ArkClaw /scheduled-tasks 表单结构，任务绑定当前项目）：
// 列表（启停/立即运行/编辑/删除/看结果会话）+ 创建/编辑表单（模板 chips + 频率五档人话
// 编译成后端 schedule + 高级设置折叠）。后端为 /v1/tasks*（owner 隔离，免管理员审批）。
import type { TaskTemplate } from './config';

import { computed, reactive, ref, watch } from 'vue';

import { IconifyIcon } from '@vben/icons';

// 本应用无 antd 组件自动解析器（a-* 标签不会被解析），必须显式导入
import {
  Button,
  Drawer,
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
  schedule: { expr?: string; kind: string; run_at?: string; every_seconds?: number; tz?: string };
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

const props = defineProps<{
  fetcher: Fetcher;
  profileKey: string;
  project: string;
}>();

const open = defineModel<boolean>('open', { required: true });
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

async function req(path: string, opts: RequestInit = {}): Promise<{ data?: any; detail?: string; ok: boolean }> {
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

// ---- 列表 ----
const tasks = ref<TaskView[]>([]);
const loading = ref(false);
const view = ref<'form' | 'list'>('list');
const editingId = ref('');

async function refresh() {
  loading.value = true;
  const r = await req('/tasks');
  loading.value = false;
  if (r.ok) tasks.value = r.data || [];
  else message.error(r.detail || '加载失败');
}

watch(open, (o) => {
  if (o) {
    view.value = 'list';
    refresh();
  }
});

// 抽屉开着时切换项目（同名路由跳转复用组件实例）：回列表并重拉，防旧项目任务串台
watch(
  () => props.project,
  () => {
    if (open.value) {
      view.value = 'list';
      refresh();
    }
  },
);

const templates = computed<TaskTemplate[]>(() => TASK_TEMPLATES[props.project] ?? []);

// ---- 表单（人话频率 ↔ 后端 schedule 编译） ----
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
const advancedOpen = ref(false);
const saving = ref(false);
// 表单解析不了的 cron（区间/步进等，可能来自管理端）：保存时原样回传，不改写成表单默认值
const rawSchedule = ref<null | TaskView['schedule']>(null);

const FREQS = [
  { key: 'daily', label: '每天' },
  { key: 'weekly', label: '每周' },
  { key: 'monthly', label: '每月' },
  { key: 'once', label: '单次' },
  { key: 'interval', label: '固定间隔' },
] as const;

function resetForm() {
  Object.assign(form, {
    name: '', prompt: '', freq: 'daily', time: '09:00', weekdays: [1], monthDay: 1,
    onceAt: '', intervalMinutes: 60, jitterMinutes: 0, timeoutSeconds: 120, imChannelId: '', imChatId: '',
  });
  rawSchedule.value = null;
}

function startCreate(tpl?: TaskTemplate) {
  resetForm();
  editingId.value = '';
  if (tpl) {
    form.name = tpl.name;
    form.prompt = tpl.prompt;
    applyScheduleToForm(tpl.schedule);
  }
  view.value = 'form';
}

function applyScheduleToForm(schedule: TaskView['schedule']) {
  rawSchedule.value = null;
  const expr = String(schedule.expr || '');
  let m: null | RegExpMatchArray;
  if (schedule.kind === 'cron' && (m = expr.match(/^(\d+) (\d+) \* \* \*$/))) {
    form.freq = 'daily';
    form.time = `${m[2]!.padStart(2, '0')}:${m[1]!.padStart(2, '0')}`;
  } else if (schedule.kind === 'cron' && (m = expr.match(/^(\d+) (\d+) \* \* ([\d,]+)$/))) {
    form.freq = 'weekly';
    form.time = `${m[2]!.padStart(2, '0')}:${m[1]!.padStart(2, '0')}`;
    form.weekdays = m[3]!.split(',').map(Number);
  } else if (schedule.kind === 'cron' && (m = expr.match(/^(\d+) (\d+) (\d+) \* \*$/))) {
    form.freq = 'monthly';
    form.time = `${m[2]!.padStart(2, '0')}:${m[1]!.padStart(2, '0')}`;
    form.monthDay = Number(m[3]);
  } else if (schedule.kind === 'once') {
    form.freq = 'once';
    // run_at 可能带时区偏移（历史数据）：解析后按浏览器本地格式化给 datetime-local
    const d = new Date(String(schedule.run_at || ''));
    const pad = (n: number) => String(n).padStart(2, '0');
    form.onceAt = Number.isNaN(d.getTime())
      ? ''
      : `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  } else if (schedule.kind === 'interval') {
    form.freq = 'interval';
    form.intervalMinutes = Math.max(1, Math.round(Number(schedule.every_seconds || 3600) / 60));
  } else if (schedule.kind === 'cron') {
    // 表单画不出来的 cron：锁定为只读原样保留，不静默改写成"每天 09:00"
    rawSchedule.value = { ...schedule };
  }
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
  advancedOpen.value = !!(form.jitterMinutes || form.imChannelId);
  applyScheduleToForm(t.schedule);
  view.value = 'form';
}

function scheduleInvalidReason(): null | string {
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
  if (form.freq === 'once') {
    // 带时区偏移的 ISO：后端按偏移换算成服务器本地时间，浏览器与服务器时区不一致也不漂移
    return { kind: 'once', run_at: new Date(form.onceAt).toISOString() };
  }
  return { kind: 'interval', every_seconds: Math.max(1, form.intervalMinutes || 60) * 60 };
}

function scheduleHuman(t: TaskView): string {
  const s = t.schedule || ({} as TaskView['schedule']);
  const expr = String(s.expr || '');
  let m: null | RegExpMatchArray;
  if (s.kind === 'cron' && (m = expr.match(/^(\d+) (\d+) \* \* \*$/)))
    return `每天 ${m[2]!.padStart(2, '0')}:${m[1]!.padStart(2, '0')}`;
  if (s.kind === 'cron' && (m = expr.match(/^(\d+) (\d+) \* \* ([\d,]+)$/))) {
    const days = m[3]!.split(',').map((d) => WEEKDAYS.find((w) => w.value === Number(d))?.label ?? d).join('、');
    return `每周${days} ${m[2]!.padStart(2, '0')}:${m[1]!.padStart(2, '0')}`;
  }
  if (s.kind === 'cron' && (m = expr.match(/^(\d+) (\d+) (\d+) \* \*$/)))
    return `每月 ${m[3]} 日 ${m[2]!.padStart(2, '0')}:${m[1]!.padStart(2, '0')}`;
  if (s.kind === 'once') return `单次 ${fmtTime(s.run_at)}`;
  if (s.kind === 'interval') return `每 ${Math.round(Number(s.every_seconds || 0) / 60)} 分钟`;
  return s.kind === 'cron' ? `cron ${expr}` : s.kind;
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
      task_name_exists: '同名任务已存在',
      task_limit_reached: '任务数量已达上限',
      once_run_at_past: '执行时间已过，请选择将来的时间',
      invalid_cron_expr: 'cron 表达式无效',
      job_running: '任务正在执行中，稍后再改',
    };
    const key = Object.keys(map).find((k) => (r.detail || '').includes(k));
    return message.error(key ? map[key]! : r.detail || '保存失败');
  }
  message.success(editingId.value ? '已保存' : '任务已创建并启用');
  view.value = 'list';
  refresh();
}

async function toggle(t: TaskView, enabled: boolean) {
  const r = await req(`/tasks/${t.job_id}`, { method: 'PATCH', body: JSON.stringify({ enabled }) });
  if (!r.ok) message.error(r.detail || '操作失败');
  refresh();
}

async function runNow(t: TaskView) {
  message.loading({ content: '正在执行…', key: `run-${t.job_id}`, duration: 0 });
  const r = await req(`/tasks/${t.job_id}/run`, { method: 'POST' });
  message.destroy(`run-${t.job_id}`);
  if (!r.ok) {
    message.error(r.detail?.includes('job_already_running') ? '任务正在执行中' : r.detail || '触发失败');
  } else if (r.data?.status === 'succeeded') {
    message.success('执行完成，点任务名查看结果');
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
  // 会话在首次执行时才创建：没跑过就别把 threadId 切到不存在的会话（会 403/状态劈叉）
  if (!t.conversation_id || !t.last_run) {
    message.info('任务还没运行过，执行后可点击查看结果会话');
    return;
  }
  emit('openConversation', t.conversation_id, t.name);
  open.value = false;
}

function runDotClass(t: TaskView): string {
  if (!t.last_run) return 'st-dot--idle';
  if (t.last_run.status === 'succeeded') return 'st-dot--ok';
  if (t.last_run.status === 'running') return 'st-dot--run';
  return 'st-dot--err';
}
</script>

<template>
  <Drawer
    v-model:open="open"
    placement="right"
    :width="480"
    :closable="false"
    :body-style="{ padding: '16px 18px' }"
  >
    <div class="st">
      <div class="st__head">
        <span class="st__title">
          <IconifyIcon icon="lucide:alarm-clock" class="st__title-icon" />
          定时任务
        </span>
        <div class="st__head-actions">
          <button v-if="view === 'list'" type="button" class="st__new" @click="startCreate()">＋ 创建定时任务</button>
          <button type="button" class="st__close" aria-label="关闭" @click="open = false">×</button>
        </div>
      </div>

      <!-- 列表视图 -->
      <template v-if="view === 'list'">
        <div v-if="templates.length > 0" class="st__tpls">
          <button v-for="tpl in templates" :key="tpl.title" type="button" class="st__tpl" @click="startCreate(tpl)">
            <span class="st__tpl-title">{{ tpl.title }}</span>
            <span class="st__tpl-sub">{{ tpl.prompt.slice(0, 24) }}…</span>
          </button>
        </div>
        <div v-if="loading" class="st__empty">加载中…</div>
        <div v-else-if="tasks.length === 0" class="st__empty">暂无定时任务，从上方模板一键创建</div>
        <div v-for="t in tasks" :key="t.job_id" class="st__card">
          <div class="st__card-main">
            <button type="button" class="st__name" :title="t.conversation_id ? '查看结果会话' : ''" @click="openResult(t)">
              <span class="st-dot" :class="runDotClass(t)"></span>
              {{ t.name }}
            </button>
            <div class="st__meta">
              {{ scheduleHuman(t) }}
              <template v-if="t.enabled && t.next_run_at"> · 下次 {{ fmtTime(t.next_run_at) }}</template>
              <template v-if="t.consecutive_failures > 0"> · 连续失败 {{ t.consecutive_failures }}</template>
              <template v-if="t.status === 'disabled' && t.consecutive_failures > 0"> · 连续失败已自动停用</template>
            </div>
            <div v-if="t.last_run?.status === 'failed'" class="st__err">上次失败：{{ t.last_run.error.slice(0, 60) }}</div>
          </div>
          <div class="st__card-actions">
            <Switch size="small" :checked="t.enabled" @change="(v: any) => toggle(t, !!v)" />
            <button type="button" class="st__act" title="立即运行" @click="runNow(t)">
              <IconifyIcon icon="lucide:play" />
            </button>
            <button type="button" class="st__act" title="编辑" @click="startEdit(t)">
              <IconifyIcon icon="lucide:pencil" />
            </button>
            <Popconfirm title="删除该任务？（历史结果会话保留）" ok-text="删除" cancel-text="取消" @confirm="remove(t)">
              <button type="button" class="st__act st__act--danger" title="删除">
                <IconifyIcon icon="lucide:trash-2" />
              </button>
            </Popconfirm>
          </div>
        </div>
      </template>

      <!-- 创建/编辑表单 -->
      <template v-else>
        <div class="st__form">
          <label class="st__label">名称 <i>*</i></label>
          <Input v-model:value="form.name" :maxlength="60" placeholder="如：标讯日报" />

          <label class="st__label">提示词 <i>*</i></label>
          <Textarea v-model:value="form.prompt" :maxlength="4000" :auto-size="{ minRows: 5, maxRows: 10 }"
            placeholder="任务执行时发给当前 Agent 的完整指令" show-count />
          <div v-if="templates.length > 0" class="st__tpl-chips">
            <button v-for="tpl in templates" :key="tpl.title" type="button" class="st__chip"
              @click="form.name = tpl.name; form.prompt = tpl.prompt; applyScheduleToForm(tpl.schedule)">
              {{ tpl.title }}
            </button>
          </div>

          <label class="st__label">执行时间 <i>*</i></label>
          <div v-if="rawSchedule" class="st__row">
            <Input :value="`cron ${rawSchedule.expr}（表单不支持编辑，保存时原样保留）`" disabled style="flex: 1" />
          </div>
          <div v-else class="st__row">
            <Select v-model:value="form.freq" style="width: 108px"
              :options="FREQS.map((f) => ({ label: f.label, value: f.key }))" />
            <Input v-if="['daily', 'monthly', 'weekly'].includes(form.freq)" v-model:value="form.time"
              type="time" style="width: 110px" />
            <InputNumber v-if="form.freq === 'monthly'" v-model:value="form.monthDay" :min="1" :max="28"
              style="width: 96px" addon-after="日" />
            <Input v-if="form.freq === 'once'" v-model:value="form.onceAt" type="datetime-local" style="width: 200px" />
            <InputNumber v-if="form.freq === 'interval'" v-model:value="form.intervalMinutes" :min="5" :max="43200"
              style="width: 130px" addon-after="分钟" />
          </div>
          <div v-if="!rawSchedule && form.freq === 'weekly'" class="st__weekdays">
            <button v-for="w in WEEKDAYS" :key="w.value" type="button" class="st__chip"
              :class="{ 'st__chip--on': form.weekdays.includes(w.value) }"
              @click="form.weekdays = form.weekdays.includes(w.value) ? form.weekdays.filter((d) => d !== w.value) : [...form.weekdays, w.value]">
              {{ w.label }}
            </button>
          </div>

          <div class="st__hint">结果自动写入「📅 {{ form.name || '任务名' }}」会话，可随时追问。</div>

          <button type="button" class="st__advanced" @click="advancedOpen = !advancedOpen">
            高级设置 {{ advancedOpen ? '▴' : '▾' }}
          </button>
          <template v-if="advancedOpen">
            <div class="st__row">
              <div class="st__adv-item">
                <label class="st__label">抖动（分钟）</label>
                <InputNumber v-model:value="form.jitterMinutes" :min="0" :max="60" style="width: 110px" />
              </div>
              <div class="st__adv-item">
                <label class="st__label">超时（秒）</label>
                <InputNumber v-model:value="form.timeoutSeconds" :min="30" :max="300" style="width: 110px" />
              </div>
            </div>
            <label class="st__label">飞书推送（可选，需管理员先在控制台配置渠道）</label>
            <div class="st__row">
              <Input v-model:value="form.imChannelId" placeholder="渠道 ID（ch_…）" style="width: 200px" />
              <Input v-model:value="form.imChatId" placeholder="群 chat_id（留空用渠道默认）" style="flex: 1" />
            </div>
          </template>

          <div class="st__form-actions">
            <Button @click="view = 'list'">取消</Button>
            <Button type="primary" :loading="saving" @click="save">
              {{ editingId ? '保存' : '创建并启用' }}
            </Button>
          </div>
        </div>
      </template>
    </div>
  </Drawer>
</template>

<style scoped>
.st {
  display: flex;
  flex-direction: column;
  gap: 12px;
  height: 100%;
  font-size: 13px;
}
.st__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.st__title {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  font-size: 15px;
  font-weight: 600;
}
.st__title-icon {
  width: 16px;
  height: 16px;
}
.st__head-actions {
  display: flex;
  gap: 8px;
  align-items: center;
}
.st__new {
  padding: 4px 12px;
  font-size: 12.5px;
  color: var(--sa-accent-fg, hsl(var(--background)));
  cursor: pointer;
  background: var(--sa-accent, hsl(var(--foreground)));
  border: none;
  border-radius: 999px;
}
.st__close {
  width: 26px;
  height: 26px;
  font-size: 16px;
  line-height: 1;
  color: var(--sa-text-2, hsl(var(--muted-foreground)));
  cursor: pointer;
  background: none;
  border: none;
}
/* 模板卡（对标 ArkClaw 模板区） */
.st__tpls {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}
.st__tpl {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 10px 12px;
  text-align: left;
  cursor: pointer;
  background: var(--sa-surface, hsl(var(--card)));
  border: 1px solid var(--sa-border, hsl(var(--border)));
  border-radius: var(--sa-r-m, 12px);
  transition: border-color 0.15s;
}
.st__tpl:hover {
  border-color: var(--sa-border-strong, hsl(var(--border)));
}
.st__tpl-title {
  font-weight: 600;
}
.st__tpl-sub {
  overflow: hidden;
  font-size: 11.5px;
  color: var(--sa-text-3, hsl(var(--muted-foreground)));
  text-overflow: ellipsis;
  white-space: nowrap;
}
.st__empty {
  padding: 28px 0;
  color: var(--sa-text-3, hsl(var(--muted-foreground)));
  text-align: center;
}
/* 任务卡 */
.st__card {
  display: flex;
  gap: 8px;
  align-items: flex-start;
  justify-content: space-between;
  padding: 10px 12px;
  background: var(--sa-surface, hsl(var(--card)));
  border: 1px solid var(--sa-border, hsl(var(--border)));
  border-radius: var(--sa-r-m, 12px);
}
.st__card-main {
  min-width: 0;
}
.st__name {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  padding: 0;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--sa-text-1, hsl(var(--foreground)));
  cursor: pointer;
  background: none;
  border: none;
}
.st__name:hover {
  text-decoration: underline;
}
.st-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
}
.st-dot--ok { background: hsl(140 60% 45%); }
.st-dot--err { background: hsl(var(--destructive, 0 70% 50%)); }
.st-dot--run { background: hsl(38 90% 50%); }
.st-dot--idle { background: var(--sa-border-strong, hsl(var(--border))); }
.st__meta {
  margin-top: 3px;
  font-size: 12px;
  color: var(--sa-text-2, hsl(var(--muted-foreground)));
}
.st__err {
  margin-top: 3px;
  font-size: 11.5px;
  color: hsl(var(--destructive, 0 70% 45%));
}
.st__card-actions {
  display: flex;
  flex: 0 0 auto;
  gap: 2px;
  align-items: center;
}
.st__act {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  font-size: 13px;
  color: var(--sa-text-2, hsl(var(--muted-foreground)));
  cursor: pointer;
  background: none;
  border: none;
  border-radius: 6px;
}
.st__act:hover {
  color: var(--sa-text-1, hsl(var(--foreground)));
  background: var(--sa-sunk, hsl(var(--muted)));
}
.st__act--danger:hover {
  color: hsl(var(--destructive, 0 70% 50%));
}
/* 表单 */
.st__form {
  display: flex;
  flex-direction: column;
  gap: 8px;
  overflow-y: auto;
}
.st__label {
  margin-top: 4px;
  font-size: 12px;
  color: var(--sa-text-2, hsl(var(--muted-foreground)));
}
.st__label i {
  font-style: normal;
  color: hsl(var(--destructive, 0 70% 50%));
}
.st__row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}
.st__adv-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.st__weekdays {
  display: flex;
  gap: 6px;
}
.st__chip {
  padding: 3px 10px;
  font-size: 12px;
  color: var(--sa-text-2, hsl(var(--muted-foreground)));
  cursor: pointer;
  background: var(--sa-sunk, hsl(var(--muted) / 0.5));
  border: 1px solid transparent;
  border-radius: 999px;
}
.st__chip--on {
  color: var(--sa-accent-fg, hsl(var(--background)));
  background: var(--sa-accent, hsl(var(--foreground)));
}
.st__tpl-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.st__hint {
  font-size: 11.5px;
  color: var(--sa-text-3, hsl(var(--muted-foreground)));
}
.st__advanced {
  align-self: flex-start;
  padding: 0;
  font-size: 12px;
  color: var(--sa-text-2, hsl(var(--muted-foreground)));
  cursor: pointer;
  background: none;
  border: none;
}
.st__form-actions {
  display: flex;
  gap: 8px;
  justify-content: flex-end;
  margin-top: 8px;
}
</style>
