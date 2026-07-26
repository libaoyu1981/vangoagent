<script setup lang="ts">
import type { EChartsOption } from '@vben/plugins/echarts';

// ECharts 图表卡片（Phase 2 对标 ArkClaw：图表包进 surface 卡片，option.title 提取为
// 卡片标题行，ECharts 自身 title 隐藏避免双标题）。保留 hover 工具条（下载/复制 PNG）。
import { computed, onMounted, ref, watch } from 'vue';

import { EchartsUI, useEcharts } from '@vben/plugins/echarts';

const props = defineProps<{ option: EChartsOption }>();

const chartRef = ref<any>();
const { renderEcharts, getChartInstance } = useEcharts(chartRef);

// option.title 可能是对象或数组（取第一个）；有 text 才升级为卡片标题行
const cardTitle = computed(() => {
  const t: any = Array.isArray(props.option?.title)
    ? props.option.title[0]
    : props.option?.title;
  return t && typeof t.text === 'string' && t.text.trim()
    ? { sub: typeof t.subtext === 'string' ? t.subtext.trim() : '', text: t.text.trim() }
    : null;
});

// 标题提取到卡片后隐藏 ECharts 内部 title；无标题时原样渲染。
// 数组形态只隐藏首个（其余 title 组件常作画布内注记，原样透传）
const renderOption = computed<EChartsOption>(() => {
  if (!cardTitle.value) return props.option;
  const t: any = props.option.title;
  return {
    ...props.option,
    title: Array.isArray(t)
      ? [{ ...t[0], show: false }, ...t.slice(1)]
      : { ...t, show: false },
  };
});

// 导出（下载/复制 PNG）时把标题还给画布：卡片头标题只在 DOM 上，
// 导出图常被脱离页面转发（微信/PPT），不能是无题裸图。同步执行无闪烁。
function exportDataUrl(): null | string {
  const inst = getChartInstance();
  if (!inst) return null;
  if (cardTitle.value) inst.setOption({ title: props.option.title as any });
  const url = inst.getDataURL({
    type: 'png',
    pixelRatio: 2,
    backgroundColor: '#fff',
  });
  if (cardTitle.value) inst.setOption({ title: (renderOption.value as any).title });
  return url;
}

onMounted(() => {
  renderEcharts(renderOption.value);
});

watch(renderOption, (opt) => {
  if (opt) renderEcharts(opt);
});

const copyStatus = ref<'' | 'done' | 'fail'>('');

function downloadPng() {
  const url = exportDataUrl();
  if (!url) return;
  const a = document.createElement('a');
  a.href = url;
  a.download = `chart-${Date.now()}.png`;
  a.click();
}

async function copyPng() {
  const url = exportDataUrl();
  if (!url) return;
  try {
    const res = await fetch(url);
    const blob = await res.blob();
    await navigator.clipboard.write([
      new ClipboardItem({ 'image/png': blob }),
    ]);
    copyStatus.value = 'done';
  } catch {
    copyStatus.value = 'fail';
  }
  setTimeout(() => (copyStatus.value = ''), 1500);
}
</script>

<template>
  <div class="sa-chart">
    <div v-if="cardTitle" class="sa-chart__head">
      <div class="sa-chart__title">{{ cardTitle.text }}</div>
      <div v-if="cardTitle.sub" class="sa-chart__sub">{{ cardTitle.sub }}</div>
    </div>
    <div class="sa-chart-toolbar">
      <button class="sa-chart-btn" title="下载 PNG" @click="downloadPng">
        <svg viewBox="0 0 20 20" fill="currentColor" width="15" height="15">
          <path d="M10 3a1 1 0 011 1v7.586l2.293-2.293a1 1 0 111.414 1.414l-4 4a1 1 0 01-1.414 0l-4-4a1 1 0 111.414-1.414L9 11.586V4a1 1 0 011-1z" />
          <path d="M4 15a1 1 0 011-1h10a1 1 0 110 2H5a1 1 0 01-1-1z" />
        </svg>
        <span>PNG</span>
      </button>
      <button class="sa-chart-btn" title="复制图片" @click="copyPng">
        <svg viewBox="0 0 20 20" fill="currentColor" width="15" height="15">
          <path d="M8 2a2 2 0 00-2 2v1H5a2 2 0 00-2 2v9a2 2 0 002 2h6a2 2 0 002-2v-1h1a2 2 0 002-2V4a2 2 0 00-2-2H8zm0 2h6v9h-1V7a2 2 0 00-2-2H8V4zm-3 3h6v9H5V7z" />
        </svg>
        <span v-if="copyStatus === 'done'">已复制</span>
        <span v-else-if="copyStatus === 'fail'">失败</span>
        <span v-else>复制</span>
      </button>
    </div>
    <EchartsUI ref="chartRef" height="360px" width="100%" />
  </div>
</template>

<style scoped>
/* surface 卡片（ArkClaw：radius 16 + 细边框，无投影） */
.sa-chart {
  position: relative;
  overflow: hidden;
  background: var(--sa-surface, hsl(var(--card)));
  border: 1px solid var(--sa-border, hsl(var(--border)));
  border-radius: var(--sa-r-l, 16px);
}

.sa-chart__head {
  padding: 14px 18px 0;
}

.sa-chart__title {
  font-size: 16px;
  font-weight: 600;
  line-height: 24px;
  color: var(--sa-text-1, hsl(var(--foreground)));
}

.sa-chart__sub {
  margin-top: 2px;
  font-size: 13px;
  color: var(--sa-text-2, hsl(var(--muted-foreground)));
}

.sa-chart-toolbar {
  position: absolute;
  top: 10px;
  right: 10px;
  z-index: 10;
  display: flex;
  gap: 4px;
  opacity: 0;
  transition: opacity 0.2s;
}

.sa-chart:hover .sa-chart-toolbar,
.sa-chart:focus-within .sa-chart-toolbar {
  opacity: 1;
}

.sa-chart-btn {
  display: inline-flex;
  gap: 3px;
  align-items: center;
  padding: 3px 8px;
  font-size: 12px;
  line-height: 1;
  color: var(--sa-text-2, hsl(var(--foreground) / 70%));
  cursor: pointer;
  background: hsl(var(--background) / 85%);
  border: 1px solid var(--sa-border, hsl(var(--border)));
  border-radius: 4px;
  backdrop-filter: blur(4px);
  transition: all 0.15s;
}

.sa-chart-btn:hover {
  color: var(--sa-text-1, hsl(var(--foreground)));
  background: hsl(var(--background));
  border-color: var(--sa-border-strong, hsl(var(--foreground) / 20%));
}
</style>
