const TRUE_VALUES = new Set(['1', 'on', 'true', 'yes']);

function flagEnabled(value: unknown) {
  return TRUE_VALUES.has(String(value ?? '').trim().toLowerCase());
}

export function isControlV2Enabled() {
  return flagEnabled(import.meta.env.VITE_CONTROL_V2_ENABLED);
}

/**
 * P2x-R0:平台 Operate 路由树的独立开关(默认关)。
 * 与 VITE_CONTROL_V2_ENABLED 相互独立;项目页不因此开关而混入 platform 聚合。
 */
export function isControlV2OperateEnabled() {
  return flagEnabled(import.meta.env.VITE_CONTROL_V2_OPERATE_ENABLED);
}
