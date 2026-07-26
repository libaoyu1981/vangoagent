<script setup lang="ts">
import AsyncState from './AsyncState.vue';

withDefaults(
  defineProps<{
    capability?: string;
    reason?: string;
    state?: 'forbidden' | 'ready' | 'unsupported';
  }>(),
  {
    capability: '',
    reason: '',
    state: 'ready',
  },
);
</script>

<template>
  <slot v-if="state === 'ready'"></slot>
  <AsyncState
    v-else
    :state="state"
    :title="state === 'forbidden' ? '权限不足' : '功能未开放'"
    :description="reason || (capability ? `需要 capability：${capability}` : '该动作在 P03 只读 Shell 中保持关闭。')"
  />
</template>
