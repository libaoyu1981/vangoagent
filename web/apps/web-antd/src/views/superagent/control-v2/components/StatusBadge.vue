<script setup lang="ts">
import { computed } from 'vue';

import { Badge as ABadge } from 'ant-design-vue';

const props = withDefaults(
  defineProps<{
    label?: string;
    status?: string;
  }>(),
  {
    label: '',
    status: 'unknown',
  },
);

const badgeStatus = computed(() => {
  const normalized = props.status.toLowerCase();
  if (['healthy', 'ok', 'ready', 'succeeded', 'success'].includes(normalized)) return 'success';
  if (['blocked', 'critical', 'error', 'failed', 'integrity_error'].includes(normalized)) return 'error';
  if (['partial', 'stale', 'warning'].includes(normalized)) return 'warning';
  if (['disabled', 'forbidden', 'unknown', 'unsupported'].includes(normalized)) return 'default';
  return 'processing';
});
</script>

<template>
  <ABadge :status="badgeStatus" :text="label || status" />
</template>
