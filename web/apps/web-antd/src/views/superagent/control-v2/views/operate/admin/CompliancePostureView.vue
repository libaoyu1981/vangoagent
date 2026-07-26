<script setup lang="ts">
import R0ProofView, {
  type R0ClosedAction,
  type R0DataBlock,
} from '../../../components/R0ProofView.vue';

const dataBlocks: R0DataBlock[] = [
  {
    label: '合规态势',
    state: 'unsupported',
    reason:
      '上游能力缺失显式呈现为 gap/unsupported,绝不显示为绿色;append-only 审计/anchor/hold 历史保留。当前无可信取数。',
  },
];

const closedActions: R0ClosedAction[] = [
  { capability: 'operate.compliance.sensitive_reveal_export', reason: '敏感 reveal/export 未开放。' },
  { capability: 'operate.compliance.policy_enforce', reason: 'policy enforce 未开放。' },
  { capability: 'operate.compliance.r4_delete_restore', reason: 'Delete/Restore(R4)未开放;Legal Hold 阻断删除且回滚不能解除 Legal Hold。' },
];
</script>

<template>
  <R0ProofView
    testid="control-v2-operate-compliance"
    platform
    :data-blocks="dataBlocks"
    :closed-actions="closedActions"
  />
</template>
