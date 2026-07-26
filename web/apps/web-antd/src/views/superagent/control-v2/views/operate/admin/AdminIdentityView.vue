<script setup lang="ts">
import R0ProofView, {
  type R0ClosedAction,
  type R0DataBlock,
} from '../../../components/R0ProofView.vue';

const dataBlocks: R0DataBlock[] = [
  {
    label: '身份 / 成员 / 角色',
    state: 'no_telemetry',
    reason:
      '项目/成员/组/角色能力包、服务账号与 workload 身份仅元数据;token 永不展示,凭据/备份密钥隐藏。scope 与 allowed_actions 仅用于 UI 收窄。当前无可信取数。',
  },
];

const closedActions: R0ClosedAction[] = [
  { capability: 'operate.admin.impersonation', reason: '假冒/break-glass 需原始 actor、原因、工单与 TTL,未开放。' },
  { capability: 'operate.admin.r4_delete_restore', reason: 'R4 删除/恢复/全局策略动作未开放。' },
];
</script>

<template>
  <R0ProofView
    testid="control-v2-operate-admin"
    platform
    :data-blocks="dataBlocks"
    :closed-actions="closedActions"
  />
</template>
