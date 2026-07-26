// Chat 纯函数：ID/时间、工具步骤分组、RunTrace 事件解析与消息回放。
// 全部无副作用/无响应式闭包（操作传入参数），从 index.vue 抽出，可独立测试（P1 解耦）。
import type { ChatMsg, FileArtifact, PlanDraft, RunTraceEvent, ToolEvent } from './types';

export const uid = () =>
  globalThis.crypto?.randomUUID?.() ?? Math.random().toString(36).slice(2);

export function nowIso() {
  return new Date().toISOString();
}

export function fmtTime(ts?: string) {
  // 相对日期格式（对标 ArkClaw"今天 22:27"）：今天/昨天 + HH:mm，更早带月日，跨年带年份
  if (!ts) return '';
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return '';
  const now = new Date();
  const hm = d.toLocaleTimeString('zh-CN', {
    hour: '2-digit',
    hour12: false,
    minute: '2-digit',
  });
  const sameDay = (a: Date, b: Date) => a.toDateString() === b.toDateString();
  if (sameDay(d, now)) return `今天 ${hm}`;
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  if (sameDay(d, yesterday)) return `昨天 ${hm}`;
  const md = `${d.getMonth() + 1}月${d.getDate()}日`;
  return d.getFullYear() === now.getFullYear()
    ? `${md} ${hm}`
    : `${d.getFullYear()}年${md} ${hm}`;
}

export function fmtTokens(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1000) return `${(n / 1000).toFixed(1)}k`;
  return String(n);
}

// 步骤时间线：把工具按"轮次"分组（同一轮并发的工具归一组），>1 组时显示步骤标签
export function toolSteps(m: ChatMsg) {
  const groups: { step: number; tools: ToolEvent[] }[] = [];
  for (const t of m.tools) {
    if (t.name === 'yc_record_plan') continue; // 计划单已单独渲染，不再显示通用工具卡
    const s = t.step ?? 1;
    const g = groups.find((x) => x.step === s);
    if (g) g.tools.push(t);
    else groups.push({ step: s, tools: [t] });
  }
  return groups;
}

export function hasSteps(m: ChatMsg) {
  return (m.tools.at(-1)?.step ?? 1) > 1; // 末工具 step=总步数；>1 才显步骤标签（O(1)，免二次分组）
}

export function runEventPayload(ev: RunTraceEvent): Record<string, any> {
  if (ev.payload && typeof ev.payload === 'object') return ev.payload;
  if (!ev.payload_json) return {};
  try {
    const parsed = JSON.parse(ev.payload_json);
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    return {};
  }
}

export function deniedReason(data: Record<string, any>) {
  if (data.rbac_denied) return '权限不足';
  if (data.rls_denied) return '数据域受限';
  if (data.input_error) return '参数错误';
  if (data.exec_error || data.is_error) return '执行失败';
  return '';
}

export function normalizeArtifactList(value: any): FileArtifact[] {
  if (!Array.isArray(value)) return [];
  return value
    .filter((item) => item && typeof item === 'object')
    .map((item) => {
      const path = String(item.path || '').replaceAll('\\', '/');
      const name = String(item.name || path.split('/').pop() || 'artifact');
      return {
        ...item,
        artifact_id: item.artifact_id || item.artifactId,
        download_url: item.download_url || item.downloadUrl,
        downloadUrl: item.downloadUrl || item.download_url,
        kind: item.kind,
        mime_type: item.mime_type || item.mimeType,
        mimeType: item.mimeType || item.mime_type,
        name,
        path,
        size: Number(item.size || 0),
        skill: item.skill,
      } as FileArtifact;
    })
    .filter((item) => item.path && item.name);
}

export function mergeArtifactList(
  current: FileArtifact[] | undefined,
  incoming: FileArtifact[],
): FileArtifact[] {
  const out = new Map<string, FileArtifact>();
  for (const item of [...(current || []), ...incoming]) {
    const key = item.artifact_id || item.downloadUrl || item.download_url || `${item.skill || ''}:${item.path}`;
    out.set(key, item);
  }
  return [...out.values()];
}

export function applyToolEndData(t: ToolEvent, data: Record<string, any>) {
  const denied = deniedReason(data);
  t.status = denied ? 'error' : 'done';
  t.denialReason = denied || undefined;
  t.toolCallId = data.tool_call_id || t.toolCallId;
  t.runId = data.run_id || t.runId;
  t.eventSeq = data.seq ?? t.eventSeq;
  t.deduped = !!data.deduped;
  t.intent = data.intent;
  t.sql = data.sql;
  t.params = data.params;
  t.rows = data.rows;
  t.columns = data.columns; // ask_data 结果的语义列名（后端随 rows 下发）
  t.coverage = data.coverage;
  t.total = data.total;
  t.desc = data.desc;
  t.durationMs = data.duration_ms;
  t.toolCount = data.tool_count;
  t.errorType = data.error_type;
  t.subagent = !!data.subagent;
  t.subTrace = data.sub_trace;
  t.backgroundJob = !!data.background_job;
  t.backgroundJobControl = !!data.background_job_control;
  t.jobId = data.job_id || t.jobId;
  t.jobStatus = data.job_status || data.status || t.jobStatus;
  t.statusUrl = data.status_url || t.statusUrl;
  t.cancelUrl = data.cancel_url || t.cancelUrl;
  if (Array.isArray(data.artifacts)) {
    t.artifacts = mergeArtifactList(t.artifacts, normalizeArtifactList(data.artifacts));
  }
}

function applyBackgroundJobData(msg: ChatMsg, payload: Record<string, any>) {
  const jobId = payload.job_id;
  if (!jobId) return;
  const t = msg.tools.find((tool) => tool.jobId === jobId);
  if (!t) return;
  t.jobStatus = payload.status || t.jobStatus;
  const artifacts = normalizeArtifactList(payload.artifacts);
  if (artifacts.length > 0) {
    t.artifacts = mergeArtifactList(t.artifacts, artifacts);
  }
}

export function planFromToolData(data: Record<string, any>): PlanDraft | undefined {
  if (data.intent === 'record_plan' && Array.isArray(data.rows)) {
    return {
      approval_id: data.approval_id,
      approval_status: data.approval_status || 'committed',
      plan_type: data.plan_type,
      plan_date: data.plan_date,
      count: data.count,
      rows: data.rows,
    };
  }
  const preview = data.preview;
  if (data.approval_requested && preview && Array.isArray(preview.rows)) {
    return {
      approval_id: data.approval_id,
      approval_status: data.approval_status || data.status || 'pending',
      plan_type: preview.plan_type,
      plan_date: preview.plan_date,
      count: preview.count,
      rows: preview.rows,
    };
  }
  return undefined;
}

export function applyApprovalEvent(
  msg: ChatMsg,
  eventType: string,
  payload: Record<string, any>,
) {
  const preview = payload.preview || {};
  if (!payload.approval_id || !Array.isArray(preview.rows)) return;
  let fallback = 'pending';
  if (eventType === 'approval_committed') fallback = 'committed';
  else if (eventType === 'approval_failed') fallback = 'failed';
  else if (eventType === 'approval_resolved' && payload.decision === 'reject')
    fallback = 'rejected';
  msg.plan = {
    ...msg.plan,
    approval_id: payload.approval_id,
    approval_status: payload.status || fallback,
    plan_type: preview.plan_type,
    plan_date: preview.plan_date,
    count: preview.count,
    rows: preview.rows,
  };
}

export function toolFinishedData(ev: RunTraceEvent) {
  const payload = runEventPayload(ev);
  const meta = payload.meta && typeof payload.meta === 'object' ? payload.meta : {};
  return {
    ...meta,
    ...payload,
    name: payload.name || meta.name,
    run_id: ev.run_id,
    seq: ev.seq,
    step: payload.step ?? meta.step,
    tool_call_id: payload.tool_call_id || meta.tool_call_id,
  };
}

export function hydrateAssistantFromRunEvents(
  msg: ChatMsg,
  events: RunTraceEvent[],
) {
  let fallbackStep = 0;
  for (const ev of events) {
    const payload = runEventPayload(ev);
    if (ev.event_type === 'tool_started') {
      fallbackStep += 1;
      msg.tools.push({
        name: payload.name || 'tool',
        status: 'running',
        args: payload.args,
        step: payload.step ?? fallbackStep,
        toolCallId: payload.tool_call_id,
        runId: ev.run_id,
        eventSeq: ev.seq,
      });
      continue;
    }
    if (ev.event_type === 'tool_finished') {
      const data = toolFinishedData(ev);
      const t =
        msg.tools.find((x) => x.toolCallId && x.toolCallId === data.tool_call_id) ||
        msg.tools.find((x) => x.name === data.name && x.status === 'running') ||
        ({
          name: data.name || 'tool',
          status: 'running',
          step: (data.step ?? fallbackStep) || 1,
          toolCallId: data.tool_call_id,
          runId: ev.run_id,
        } as ToolEvent);
      if (!msg.tools.includes(t)) msg.tools.push(t);
      applyToolEndData(t, data);
      if (Array.isArray(data.sources) && data.sources.length > 0) msg.sources.push(...data.sources);
      const plan = planFromToolData(data);
      if (plan) msg.plan = plan;
      continue;
    }
    if (ev.event_type.startsWith('background_job_')) {
      applyBackgroundJobData(msg, payload);
      continue;
    }
    if (ev.event_type.startsWith('approval_')) {
      applyApprovalEvent(msg, ev.event_type, payload);
      continue;
    }
    if (ev.event_type === 'final') {
      msg.finishReason = payload.finish_reason || msg.finishReason;
      msg.activeSkill = payload.active_skill || msg.activeSkill;
      msg.skillPackage = payload.skill_package || msg.skillPackage;
      msg.skillVersion = payload.skill_version || msg.skillVersion;
      if (payload.usage) msg.usage = payload.usage;
    }
  }
  for (const t of msg.tools) {
    if (t.status === 'running') t.status = 'done';
  }
}

export function hydrateMessagesFromRunTrace(
  nextMessages: ChatMsg[],
  events: RunTraceEvent[],
) {
  if (events.length === 0) return;
  const groups: RunTraceEvent[][] = [];
  const byRun = new Map<string, RunTraceEvent[]>();
  for (const ev of events) {
    if (!ev.run_id) continue;
    let group = byRun.get(ev.run_id);
    if (!group) {
      group = [];
      byRun.set(ev.run_id, group);
      groups.push(group);
    }
    group.push(ev);
  }
  const assistantMessages = nextMessages.filter((m) => m.role === 'assistant');
  groups.forEach((group, index) => {
    const msg = assistantMessages[index];
    if (msg) hydrateAssistantFromRunEvents(msg, group);
  });
}
