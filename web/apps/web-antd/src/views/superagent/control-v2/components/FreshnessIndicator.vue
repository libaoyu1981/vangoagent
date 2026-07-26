<script setup lang="ts">
import { computed } from 'vue';

import { Tag as ATag } from 'ant-design-vue';

const props = withDefaults(
  defineProps<{
    asOf?: string;
    stale?: boolean;
  }>(),
  {
    asOf: '',
    stale: false,
  },
);

const color = computed(() => (props.stale ? 'warning' : 'default'));
</script>

<template>
  <ATag :color="color">
    <span v-if="asOf">as_of {{ asOf }}</span>
    <span v-else>as_of unknown</span>
  </ATag>
</template>
