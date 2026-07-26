<script setup lang="ts">
import { Card as ACard, Tag as ATag } from 'ant-design-vue';

import AsyncState from '../control-v2/components/AsyncState.vue';
import CapabilityGate from '../control-v2/components/CapabilityGate.vue';
import StatusBadge from '../control-v2/components/StatusBadge.vue';
import { P16_WORKSPACE_V2_BUILD_PROOF } from './index';

/**
 * P16 /workspace Portfolio build-proof（真实 Vue 组件,拆除"路由 component 指向非组件模块"哑弹）。
 *
 * 无可信 Portfolio 读端点(P16 gated),因此**不 fetch、不造数、无渲染期 new Date()**。
 * 该组件仅证明形态,且其所在路由 P16_WORKSPACE_PORTFOLIO_ROUTE **本批不注册**
 * （见 workspacePortfolio.ts 的 P16_WORKSPACE_PORTFOLIO_REGISTERED=false 静态断言与单测）。
 */
const fieldStates = P16_WORKSPACE_V2_BUILD_PROOF.fieldStates;

// 机器码字段 → 中文标签(机器码按 i18n ADR 保留于技术详情语义)
const FIELD_LABELS: Record<string, string> = {
  alerts: '告警',
  cost: '成本',
  endpoint: 'Endpoint',
  platformTotals: '平台合计',
  quality: '质量',
  revision: 'Revision',
};

const dataFields = Object.entries(fieldStates).map(([key, state]) => ({
  key,
  label: FIELD_LABELS[key] ?? key,
  // not_applicable 归为 unsupported 呈现(平台合计不在项目 scope);其余按原状态。
  state: (state === 'not_applicable' ? 'unsupported' : state) as
    | 'no_telemetry'
    | 'unsupported',
  machineCode: `${key}:${state}`,
}));
</script>

<template>
  <section class="p16-portfolio-proof" data-testid="control-v2-workspace-portfolio">
    <ACard class="p16-portfolio-proof__card" :bordered="false">
      <div class="p16-portfolio-proof__header">
        <div>
          <p class="p16-portfolio-proof__eyebrow">VangoAgent Workspace Portfolio（P16 build-proof）</p>
          <h2>项目组合总览</h2>
          <p>
            /workspace Portfolio 入口仅为构建证明,不是 scope 层;本批不接入可信 Portfolio 读端点,
            Revision / Endpoint / 质量 / 成本 / 告警 一律显式 unsupported / no_telemetry。
          </p>
        </div>
        <div class="p16-portfolio-proof__meta">
          <StatusBadge status="unsupported" label="P16 · 未开放" />
          <ATag color="warning">该路由本批不注册</ATag>
        </div>
      </div>
    </ACard>

    <ACard
      v-for="field in dataFields"
      :key="field.key"
      class="p16-portfolio-proof__card"
      :title="field.label"
      :bordered="false"
    >
      <AsyncState
        :state="field.state"
        :title="field.label"
        :description="`P16 build-proof:该字段未接入可信读模型（machine_code: ${field.machineCode}）。`"
      />
    </ACard>

    <ACard class="p16-portfolio-proof__card" title="未开放动作" :bordered="false">
      <CapabilityGate
        state="unsupported"
        capability="workspace.portfolio.production_pilot"
        reason="P16 构建完成不等于可生产灰度;Portfolio 生产 pilot(P17)与写动作未开放。"
      />
    </ACard>
  </section>
</template>

<style scoped>
.p16-portfolio-proof {
  display: grid;
  gap: 16px;
  padding: 16px;
}

.p16-portfolio-proof__header {
  display: flex;
  gap: 16px;
  justify-content: space-between;
}

.p16-portfolio-proof__eyebrow {
  margin: 0 0 4px;
  font-size: 12px;
  color: hsl(var(--muted-foreground));
  text-transform: uppercase;
}

.p16-portfolio-proof__header h2 {
  margin: 0;
  font-size: 18px;
  font-weight: 650;
}

.p16-portfolio-proof__header p {
  margin: 4px 0 0;
  color: hsl(var(--muted-foreground));
}

.p16-portfolio-proof__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: flex-start;
  justify-content: flex-end;
}

@media (max-width: 900px) {
  .p16-portfolio-proof__header {
    display: grid;
  }
}
</style>
