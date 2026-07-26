<script setup lang="ts">
// 类型统一走 ./types.ts 单一来源（Phase 4 清理本地重复 interface）
import type { WeighbillDraft } from './types';

import { reactive, watch } from 'vue';

import { Button, Input } from 'ant-design-vue';

const props = defineProps<{ draft: WeighbillDraft }>();
const emit = defineEmits<{ confirm: [edits: Record<string, any>] }>();

// 展示字段（对齐 weighbill 宽表的关键列）
const FIELDS: { key: string; label: string }[] = [
  { key: 'vehicle_no', label: '车号' },
  { key: 'material_name', label: '煤种' },
  { key: 'gross_weight_t', label: '毛重(吨)' },
  { key: 'tare_weight_t', label: '皮重(吨)' },
  { key: 'net_weight_t', label: '净重(吨)' },
  { key: 'gross_time', label: '过毛时间' },
  { key: 'station_name', label: '站点' },
  { key: 'shipper', label: '发货' },
  { key: 'consignee', label: '收货' },
  { key: 'carrier', label: '承运' },
  { key: 'source_system', label: '来源系统' },
];

const form = reactive<Record<string, any>>({});
watch(
  () => props.draft.recognized,
  (rec) => {
    if (rec) for (const k in rec) form[k] = rec[k];
  },
  { immediate: true },
);

// 只把改动过的字段作为 edits 回传（后端按白名单覆盖）
function onConfirm() {
  const rec = props.draft.recognized || {};
  const edits: Record<string, any> = {};
  for (const { key } of FIELDS) {
    if (form[key] !== rec[key]) edits[key] = form[key] === '' ? null : form[key];
  }
  emit('confirm', edits);
}
</script>

<template>
  <div class="wb" :class="{ 'wb--done': draft.status === 'confirmed' }">
    <div v-if="draft._recognizing" class="wb__loading">
      <span class="wb__spin"></span> 正在识别磅单
      <span v-if="draft.name" class="wb__fn">{{ draft.name }}</span>…
    </div>
    <div v-else-if="draft._error" class="wb__err">⚠ {{ draft._error }}</div>
    <template v-else>
      <div class="wb__head">
        <span class="wb__title">
          🧾 磅单识别{{ draft.status === 'confirmed' ? '' : '（请核对后入库）' }}
        </span>
        <span v-if="draft.status === 'confirmed'" class="wb__ok">
          ✓ 已入库 #{{ draft.weighbill_id }}
        </span>
      </div>
      <div
        v-if="draft.issues?.length && draft.status !== 'confirmed'"
        class="wb__issues"
      >
        ⚠ {{ draft.issues.join('；') }}
      </div>
      <div class="wb__grid">
        <label v-for="f in FIELDS" :key="f.key" class="wb__field">
          <span class="wb__label">{{ f.label }}</span>
          <Input
            v-if="draft.status !== 'confirmed'"
            v-model:value="form[f.key]"
            size="small"
            placeholder="—"
          />
          <span v-else class="wb__val">{{ form[f.key] ?? '—' }}</span>
        </label>
      </div>
      <div v-if="draft.status !== 'confirmed'" class="wb__foot">
        <Button
          type="primary"
          size="small"
          :loading="draft._confirming"
          @click="onConfirm"
        >
          确认入库
        </Button>
        <span class="wb__hint">核对/修正无误后入库 · AI 仅识别，入库以你确认为准</span>
      </div>
    </template>
  </div>
</template>

<style scoped>
.wb {
  width: 100%;
  max-width: 560px;
  padding: 12px 14px;
  background: hsl(var(--card));
  border: 1px solid hsl(var(--border));
  border-left: 3px solid hsl(var(--primary));
  border-radius: 10px;
}
.wb--done {
  border-left-color: hsl(140 60% 45%);
  opacity: 0.92;
}
.wb__loading {
  display: flex;
  gap: 6px;
  align-items: center;
  font-size: 13px;
  color: hsl(var(--muted-foreground));
}
.wb__spin {
  width: 12px;
  height: 12px;
  border: 2px solid hsl(var(--muted-foreground) / 0.3);
  border-top-color: hsl(var(--primary));
  border-radius: 50%;
  animation: wb-spin 0.7s linear infinite;
}
@keyframes wb-spin {
  to {
    transform: rotate(360deg);
  }
}
.wb__fn {
  color: hsl(var(--foreground));
}
.wb__err {
  font-size: 13px;
  color: hsl(0 70% 45%);
}
.wb__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}
.wb__title {
  font-size: 13px;
  font-weight: 600;
}
.wb__ok {
  font-size: 12px;
  font-weight: 600;
  color: hsl(140 55% 38%);
}
.wb__issues {
  padding: 5px 9px;
  margin-bottom: 8px;
  font-size: 12px;
  color: hsl(38 90% 36%);
  background: hsl(38 90% 50% / 0.1);
  border-radius: 6px;
}
.wb__grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 6px 12px;
}
.wb__field {
  display: flex;
  gap: 6px;
  align-items: center;
}
.wb__label {
  flex: 0 0 64px;
  font-size: 12px;
  color: hsl(var(--muted-foreground));
}
.wb__val {
  font-size: 13px;
  font-weight: 500;
}
.wb__foot {
  display: flex;
  gap: 10px;
  align-items: center;
  margin-top: 12px;
}
.wb__hint {
  font-size: 11px;
  color: hsl(var(--muted-foreground));
}
</style>
