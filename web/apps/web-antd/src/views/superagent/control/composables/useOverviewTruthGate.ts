import type { ControlTruthState } from '../useSuperAgentControlData';

export type CockpitTone = 'bad' | 'info' | 'ok' | 'unknown' | 'warning';

export interface OverviewTruthGate {
  /** truth state 未就绪时,KPI/风险条不得给出 0 + 绿色结论 */
  blocked: boolean;
  detail: string;
  label: string;
  tone: CockpitTone;
}

export const CONTROL_TRUTH_STATE_LABELS: Record<ControlTruthState, string> = {
  empty: '暂无数据',
  error: '加载失败',
  forbidden: '无权限查看',
  integrity_error: '数据完整性异常',
  loading: '加载中',
  no_telemetry: '暂无遥测',
  partial: '部分数据可用',
  ready: '数据就绪',
  stale: '响应作用域失配',
  unknown: '尚未加载',
  unsupported: '接口未支持',
};

const GATE_DETAILS: Partial<Record<ControlTruthState, string>> = {
  empty: '摘要接口返回为空,不代表没有风险',
  error: '摘要接口加载失败,风险结论不可用',
  forbidden: '当前身份无权读取摘要,风险结论不可用',
  integrity_error: '响应完整性校验失败,请联系平台管理员',
  loading: '摘要数据加载中,请稍候',
  no_telemetry: '尚无遥测数据,不代表没有风险',
  partial: '部分数据源失败,以下结论仅覆盖已加载部分',
  stale: '响应作用域与当前选择不一致,已丢弃数据',
  unknown: '摘要尚未加载,不参与风险结论',
  unsupported: '当前后端不支持该摘要接口',
};

function toneForState(state: ControlTruthState): CockpitTone {
  if (state === 'ready') return 'ok';
  if (['error', 'forbidden', 'integrity_error'].includes(state)) return 'bad';
  if (['partial', 'stale'].includes(state)) return 'warning';
  return 'unknown';
}

export function overviewTruthGate(state: ControlTruthState): OverviewTruthGate {
  return {
    blocked: state !== 'ready',
    detail: GATE_DETAILS[state] ?? '数据状态未知,不参与风险结论',
    label: CONTROL_TRUTH_STATE_LABELS[state] ?? String(state),
    tone: toneForState(state),
  };
}
