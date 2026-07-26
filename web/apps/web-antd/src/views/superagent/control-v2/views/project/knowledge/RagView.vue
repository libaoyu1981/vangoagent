<script setup lang="ts">
import { Card as ACard, Tag as ATag } from 'ant-design-vue';

import AsyncState from '../../../components/AsyncState.vue';
import CapabilityGate from '../../../components/CapabilityGate.vue';
import FreshnessIndicator from '../../../components/FreshnessIndicator.vue';
import GenericReadOnlyDataView from '../generic/GenericReadOnlyDataView.vue';
</script>

<template>
  <AsyncState
    state="partial"
    title="Secure RAG / Knowledge 只读边界已懒加载"
    description="P07 当前只证明 tenant/project/profile 边界与 metadata-only 读取；B-02 未签署前不开放 sensitive reveal/export，Stage 0 environment 能力标记为 unsupported。"
  />

  <ACard class="control-v2-view-card" title="P07 RAG / Knowledge route 边界" :bordered="false">
    <div class="control-v2-view-card__meta">
      <ATag color="blue">read-only</ATag>
      <ATag>lazy chunk</ATag>
      <ATag color="orange">metadata-only</ATag>
      <ATag color="red">environment unsupported</ATag>
      <FreshnessIndicator stale />
    </div>
    <p>
      该 route 只承载 config、quality、ops、rollout、registry、mapping 的渐进披露入口；真实 scope query
      必须消费 P01 契约，不能猜测 project/profile，也不能通过空 environment_id 共享可写 Memory/Knowledge。
    </p>
    <p>provider private document/dataset/index ID、RAG chunk、query、Memory content、SecretRef 与内部路径默认不展示。</p>
    <CapabilityGate
      state="unsupported"
      capability="rag:rollout"
      reason="RAG rollout/enable/reveal/export 属 P07 后续受控 Gate；P13 前 Environment Binding 未完成，当前保持 unsupported。"
    />
  </ACard>

  <GenericReadOnlyDataView />
</template>

<style scoped>
.control-v2-view-card {
  margin-top: 16px;
}

.control-v2-view-card__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 8px;
}
</style>
