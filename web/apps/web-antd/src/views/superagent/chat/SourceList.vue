<script setup lang="ts">
// 来源/引用：后端 tool_end.meta.sources（notice_search/budget 产出）。
// 类型统一走 ./types.ts 单一来源（Phase 4 清理本地重复 interface）
import type { Source } from './types';

import { ref } from 'vue';

defineProps<{ sources: Source[] }>();
const open = ref(true);
</script>

<template>
  <div class="sa-src">
    <button type="button" class="sa-src__head" :aria-expanded="open" @click="open = !open">
      <span>来源 · {{ sources.length }}</span>
      <span class="sa-src__chev">{{ open ? '▾' : '▸' }}</span>
    </button>
    <ol v-if="open" class="sa-src__list">
      <li v-for="(s, i) in sources" :key="s.url || i" class="sa-src__item">
        <span class="sa-src__idx">{{ i + 1 }}</span>
        <a
          v-if="s.url"
          :href="s.url"
          target="_blank"
          rel="noopener noreferrer"
          class="sa-src__title"
        >{{ s.title || s.url }}</a>
        <span v-else class="sa-src__title">{{ s.title || '（无标题）' }}</span>
        <span v-if="s.budget" class="sa-src__meta">{{ s.budget }}</span>
        <span v-else-if="typeof s.score === 'number'" class="sa-src__meta">
          {{ s.score.toFixed(2) }}
        </span>
      </li>
    </ol>
  </div>
</template>

<style scoped>
.sa-src {
  /* 消息体是 flex gap 布局，块不自带外距（与 tokens.css 的 .sa-atts 同理） */
  border: 1px solid hsl(var(--border));
  border-radius: 8px;
}
.sa-src__head {
  display: flex;
  gap: 6px;
  align-items: center;
  width: 100%;
  padding: 5px 10px;
  font-size: 12px;
  font-weight: 600;
  color: hsl(var(--muted-foreground));
  text-align: left;
  cursor: pointer;
  background: none;
  border: none;
}
.sa-src__chev {
  margin-left: auto;
}
.sa-src__list {
  margin: 0;
  padding: 2px 10px 8px;
  list-style: none;
}
.sa-src__item {
  display: flex;
  gap: 8px;
  align-items: baseline;
  padding: 3px 0;
  font-size: 12.5px;
  line-height: 1.5;
}
.sa-src__idx {
  flex: 0 0 18px;
  color: hsl(var(--muted-foreground));
  text-align: right;
}
.sa-src__title {
  flex: 1;
  min-width: 0;
  color: hsl(var(--primary));
  word-break: break-word;
}
.sa-src__title:hover {
  text-decoration: underline;
}
.sa-src__meta {
  flex: 0 0 auto;
  font-size: 11.5px;
  color: hsl(var(--muted-foreground));
}
</style>
