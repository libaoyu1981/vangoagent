<script setup lang="ts">
import { onErrorCaptured, ref, watch } from 'vue';
import { useRoute } from 'vue-router';

import AsyncState from '../components/AsyncState.vue';

const route = useRoute();
const error = ref<Error | null>(null);

onErrorCaptured((captured) => {
  error.value = captured instanceof Error ? captured : new Error(String(captured));
  return false;
});

watch(
  () => route.fullPath,
  () => {
    error.value = null;
  },
);
</script>

<template>
  <AsyncState
    v-if="error"
    state="error"
    title="视图加载失败"
    :description="error.message"
  />
  <slot v-else></slot>
</template>
