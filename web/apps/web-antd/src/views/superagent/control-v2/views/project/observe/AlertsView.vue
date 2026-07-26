<script setup lang="ts">
import R0ProofView, {
  type R0ClosedAction,
  type R0DataBlock,
} from '../../../components/R0ProofView.vue';

/**
 * P23 运行时硬关闭证明(机器可校验)。
 *
 * 契约门禁 tests/test_p23_alert_incident_contract.py::test_p23_frontend_and_helpers_keep_runtime_closed
 * 逐字校验这些常量,确保 P23 未开放期间不会被悄悄打开;其语义与下方 closedActions 的
 * CapabilityGate unsupported 一致(UI 关闭 + 机器可读关闭,双侧显式)。
 */
const productionSwitchAllowed = false;
const realNotificationAllowed = false;
const automaticActionAllowed = false;
const contentIncluded = false;

defineExpose({
  automaticActionAllowed,
  contentIncluded,
  productionSwitchAllowed,
  realNotificationAllowed,
});

const dataBlocks: R0DataBlock[] = [
  {
    label: '规则评估',
    state: 'no_telemetry',
    reason: '未接入生产告警规则评估;缺遥测覆盖时按 no_telemetry 呈现,绝不显示为 0 或绿色。',
  },
  {
    label: '事件下钻',
    state: 'no_telemetry',
    reason: '活跃告警到失败 Span 的 scope-safe 深链未接入可信数据,受限于三次主交互内的证明形态。',
  },
  {
    label: '通知回执',
    state: 'no_telemetry',
    reason: '真实通知未开放;失败保留状态并进入 DLQ,当前仅为 dry-run/DLQ 证明。',
  },
];

const closedActions: R0ClosedAction[] = [
  { capability: 'observe.alerts.production_switch', reason: '生产告警评估开关未开放。' },
  { capability: 'observe.alerts.real_notification', reason: '真实通知发送未开放。' },
  { capability: 'observe.alerts.automatic_action', reason: '自动回滚 / 高风险处置未开放。' },
];
</script>

<template>
  <R0ProofView
    testid="control-v2-observe-alerts"
    :data-blocks="dataBlocks"
    :closed-actions="closedActions"
  />
</template>
