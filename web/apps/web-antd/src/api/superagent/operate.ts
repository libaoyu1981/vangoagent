export const controlV2OperateEnabled = false;
export const platformRouteAllowed = false;
export const crossTenantOperateAllowed = false;
export const costQuotaAuthoritative = false;
export const r3r4PlatformActionsAllowed = false;

export interface OperateProofState {
  platform_route_allowed: false;
  cross_tenant_operate_allowed: false;
  cost_quota_authoritative: false;
  r3_r4_platform_actions_allowed: false;
  state: 'unsupported/no_telemetry' | 'local_proof';
}

export function getOperateProofState(): OperateProofState {
  return {
    platform_route_allowed: platformRouteAllowed,
    cross_tenant_operate_allowed: crossTenantOperateAllowed,
    cost_quota_authoritative: costQuotaAuthoritative,
    r3_r4_platform_actions_allowed: r3r4PlatformActionsAllowed,
    state: 'local_proof',
  };
}
