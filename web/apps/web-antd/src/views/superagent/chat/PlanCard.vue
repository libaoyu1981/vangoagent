<script setup lang="ts">
// 类型统一走 ./types.ts 单一来源（Phase 4 清理本地重复 interface）
import type { PlanDraft } from './types';

import { Button } from 'ant-design-vue';

defineProps<{ plan: PlanDraft }>();
defineEmits<{
  approve: [];
  reject: [];
}>();

const TYPE_LABEL: Record<string, string> = {
  MONTHLY: '月度计划',
  DAILY: '每日计划',
  DAILY_ADJUST: '每日调整',
};

const STATUS_LABEL: Record<string, string> = {
  committed: '已下达',
  failed: '提交失败',
  pending: '待审批',
  rejected: '已拒绝',
};
</script>

<template>
  <div class="pc">
    <div v-if="plan._ingesting" class="pc__loading">
      <span class="pc__spin"></span> 正在解析计划…
    </div>
    <div v-else-if="plan._error" class="pc__err">⚠ {{ plan._error }}</div>
    <template v-else>
      <div class="pc__head">
        <span class="pc__title">
          📋 运输计划单
          <span class="pc__badge" :class="`pc__badge--${plan.approval_status || 'committed'}`">
            {{ STATUS_LABEL[plan.approval_status || 'committed'] || plan.approval_status }}
          </span>
        </span>
        <span class="pc__meta">
          {{ TYPE_LABEL[plan.plan_type || ''] || plan.plan_type }}
          <template v-if="plan.plan_date"> · {{ plan.plan_date }}</template>
          · 共 {{ plan.count }} 条
        </span>
      </div>
      <table class="pc__table">
        <thead>
          <tr>
            <th>发货源</th>
            <th>煤种</th>
            <th>目的地</th>
            <th class="pc__num">计划量(吨)</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(r, ri) in plan.rows || []" :key="ri">
            <td>{{ r.source_name || '—' }}</td>
            <td>{{ r.coal_type || '—' }}</td>
            <td>{{ r.dest_name || '—' }}</td>
            <td class="pc__num">{{ r.quantity_ton ?? '—' }}</td>
          </tr>
        </tbody>
      </table>
      <div class="pc__hint">
        <template v-if="plan.approval_status === 'pending'">
          审批通过前不会写入运输计划表
        </template>
        <template v-else>
          每日调整会自动覆盖同（日期 + 源 + 煤种 + 目的）的旧版本
        </template>
      </div>
      <div v-if="plan.approval_status === 'pending'" class="pc__actions">
        <Button size="small" danger :disabled="plan._resolving" @click="$emit('reject')">
          拒绝
        </Button>
        <Button size="small" type="primary" :loading="plan._resolving" @click="$emit('approve')">
          批准下达
        </Button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.pc {
  width: 100%;
  max-width: 560px;
  padding: 12px 14px;
  background: hsl(var(--card));
  border: 1px solid hsl(var(--border));
  border-left: 3px solid hsl(210 80% 55%);
  border-radius: 10px;
}
.pc__loading {
  display: flex;
  gap: 6px;
  align-items: center;
  font-size: 13px;
  color: hsl(var(--muted-foreground));
}
.pc__spin {
  width: 12px;
  height: 12px;
  border: 2px solid hsl(var(--muted-foreground) / 0.3);
  border-top-color: hsl(210 80% 55%);
  border-radius: 50%;
  animation: pc-spin 0.7s linear infinite;
}
@keyframes pc-spin {
  to {
    transform: rotate(360deg);
  }
}
.pc__err {
  font-size: 13px;
  color: hsl(0 70% 45%);
}
.pc__head {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: baseline;
  justify-content: space-between;
  margin-bottom: 8px;
}
.pc__title {
  font-size: 13px;
  font-weight: 600;
}
.pc__badge {
  padding: 1px 7px;
  margin-left: 4px;
  font-size: 11px;
  font-weight: 600;
  color: hsl(140 55% 38%);
  background: hsl(140 55% 45% / 0.12);
  border-radius: 6px;
}
.pc__badge--pending {
  color: hsl(38 85% 35%);
  background: hsl(38 85% 45% / 0.14);
}
.pc__badge--rejected,
.pc__badge--failed {
  color: hsl(0 70% 45%);
  background: hsl(0 70% 45% / 0.12);
}
.pc__badge--committed {
  color: hsl(140 55% 38%);
  background: hsl(140 55% 45% / 0.12);
}
.pc__meta {
  font-size: 12px;
  color: hsl(var(--muted-foreground));
}
.pc__table {
  width: 100%;
  font-size: 12.5px;
  border-collapse: collapse;
}
.pc__table th,
.pc__table td {
  padding: 4px 8px;
  text-align: left;
  border-bottom: 1px solid hsl(var(--border));
}
.pc__table th {
  font-weight: 600;
  color: hsl(var(--muted-foreground));
}
.pc__num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.pc__hint {
  margin-top: 8px;
  font-size: 11px;
  color: hsl(var(--muted-foreground));
}
.pc__actions {
  display: flex;
  gap: 8px;
  justify-content: flex-end;
  margin-top: 10px;
}
</style>
