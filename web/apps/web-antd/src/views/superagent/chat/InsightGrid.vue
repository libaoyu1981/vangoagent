<script setup lang="ts">
import type { InsightBlock } from './contentSegments';

import { MarkdownView } from '#/components/markdown-view';

defineProps<{
  insights: InsightBlock[];
}>();
</script>

<template>
  <div class="sa-insights" aria-label="重点结论">
    <section v-for="item in insights" :key="item.id" class="sa-insight">
      <h4 class="sa-insight__title">{{ item.title }}</h4>
      <MarkdownView
        v-if="item.content"
        class="sa-insight__body"
        :content="item.content"
      />
    </section>
  </div>
</template>

<style scoped>
.sa-insights {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
  gap: 10px;
  max-width: 100%;
}

.sa-insight {
  min-width: 0;
  padding: 8px 12px 8px 11px;
  border-left: 3px solid hsl(var(--primary) / 0.48);
  border-radius: 0 7px 7px 0;
  box-shadow: inset 0 0 0 1px var(--sa-border, hsl(var(--border)));
}

.sa-insight__title {
  margin: 0 0 4px;
  font-size: 14px;
  font-weight: 650;
  line-height: 22px;
  color: var(--sa-text-1, hsl(var(--foreground)));
}

.sa-insight__body {
  font-size: 14px;
  line-height: 22px;
}
</style>
