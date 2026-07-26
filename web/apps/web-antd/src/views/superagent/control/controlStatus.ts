export const CONTROL_RISK_TEXT: Record<string, string> = {
  high: '高风险',
  low: '低风险',
  medium: '中风险',
};

export const CONTROL_STATUS_TEXT: Record<string, string> = {
  accepted: '已接收',
  active: '生效中',
  approved: '已批准',
  available: '可用',
  blocked: '已阻断',
  closed: '关闭',
  committed: '已提交',
  committing: '提交中',
  configured: '已配置',
  dead_letter: '死信',
  disabled: '已停用',
  enabled: '已启用',
  error: '异常',
  expired: '已过期',
  failed: '失败',
  healthy: '健康',
  installed: '已安装',
  internal: '内部',
  missing: '缺失',
  no_go: '不通过',
  no_go_fix: '需修复',
  not_called: '未调用',
  ok: '正常',
  open: '开启',
  pending: '待处理',
  pending_review: '待审查',
  proposed: '待审批',
  quarantined: '已隔离',
  ready: '就绪',
  rejected: '已拒绝',
  resolved: '已解析',
  rolled_back: '已回滚',
  running: '运行中',
  same: '未变化',
  succeeded: '成功',
  unsigned: '未签名',
  unavailable: '不可用',
  unknown: '未知',
  verified: '已验证',
};

type ControlStatusTone = 'bad' | 'info' | 'muted' | 'ok' | 'warning';

type ControlStatusMeta = {
  tagColor: string;
  tone: ControlStatusTone;
};

const UNKNOWN_STATUS_META: ControlStatusMeta = { tagColor: 'default', tone: 'muted' };

const CONTROL_STATUS_META: Record<string, ControlStatusMeta> = {
  active: { tagColor: 'green', tone: 'ok' },
  approved: { tagColor: 'green', tone: 'ok' },
  available: { tagColor: 'green', tone: 'ok' },
  committed: { tagColor: 'green', tone: 'ok' },
  configured: { tagColor: 'green', tone: 'ok' },
  enabled: { tagColor: 'green', tone: 'ok' },
  healthy: { tagColor: 'green', tone: 'ok' },
  installed: { tagColor: 'green', tone: 'ok' },
  ok: { tagColor: 'green', tone: 'ok' },
  ready: { tagColor: 'green', tone: 'ok' },
  resolved: { tagColor: 'green', tone: 'ok' },
  succeeded: { tagColor: 'green', tone: 'ok' },
  verified: { tagColor: 'green', tone: 'ok' },

  accepted: { tagColor: 'blue', tone: 'info' },
  committing: { tagColor: 'blue', tone: 'info' },
  running: { tagColor: 'blue', tone: 'info' },

  pending: { tagColor: 'orange', tone: 'warning' },
  pending_review: { tagColor: 'orange', tone: 'warning' },
  proposed: { tagColor: 'orange', tone: 'warning' },

  blocked: { tagColor: 'red', tone: 'bad' },
  dead_letter: { tagColor: 'red', tone: 'bad' },
  error: { tagColor: 'red', tone: 'bad' },
  failed: { tagColor: 'red', tone: 'bad' },
  missing: { tagColor: 'red', tone: 'bad' },
  rejected: { tagColor: 'red', tone: 'bad' },
  unavailable: { tagColor: 'red', tone: 'bad' },

  closed: { tagColor: 'default', tone: 'muted' },
  disabled: { tagColor: 'default', tone: 'muted' },
  expired: { tagColor: 'default', tone: 'muted' },
  internal: { tagColor: 'default', tone: 'muted' },
  not_called: { tagColor: 'default', tone: 'muted' },
  quarantined: { tagColor: 'default', tone: 'muted' },
  rolled_back: { tagColor: 'default', tone: 'muted' },
  same: { tagColor: 'default', tone: 'muted' },
  unsigned: { tagColor: 'default', tone: 'muted' },
  unknown: UNKNOWN_STATUS_META,
};

export function controlStatusText(value?: string) {
  const key = String(value || 'unknown').toLowerCase();
  return CONTROL_STATUS_TEXT[key] || String(value || '未知');
}

export function controlRiskText(value?: string) {
  const key = String(value || 'medium').toLowerCase();
  return CONTROL_RISK_TEXT[key] || String(value || '中风险');
}

export function controlStatusMeta(value?: string): ControlStatusMeta {
  const key = String(value || 'unknown').toLowerCase();
  return CONTROL_STATUS_META[key] || UNKNOWN_STATUS_META;
}

export function controlStatusTagColor(value?: string) {
  return controlStatusMeta(value).tagColor;
}
