<script setup lang="ts">
import type { FileArtifact } from './types';

import { computed, ref } from 'vue';

import { IconifyIcon } from '@vben/icons';

const props = defineProps<{
  artifacts: FileArtifact[];
  compact?: boolean;
}>();

const emit = defineEmits<{
  download: [artifact: FileArtifact];
  preview: [artifact: FileArtifact];
}>();

const openKey = ref('');

const visibleArtifacts = computed(() =>
  (props.artifacts || []).filter((item) => item?.path && item?.name),
);

function artifactKey(item: FileArtifact, index: number) {
  return item.artifact_id || item.downloadUrl || item.download_url || `${item.skill || ''}:${item.path}:${index}`;
}

function iconOf(item: FileArtifact) {
  const kind = String(item.kind || item.path.split('.').pop() || '').toLowerCase();
  if (['xlsx', 'xls', 'csv'].includes(kind)) return 'lucide:file-spreadsheet';
  if (kind === 'pdf') return 'lucide:file-text';
  if (['png', 'jpg', 'jpeg', 'webp'].includes(kind)) return 'lucide:file-image';
  if (kind === 'zip') return 'lucide:file-archive';
  if (['md', 'txt', 'json'].includes(kind)) return 'lucide:file-type-2';
  return 'lucide:file';
}

function formatBytes(value?: number) {
  const size = Number(value || 0);
  if (!Number.isFinite(size) || size <= 0) return '';
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  if (size < 1024 * 1024 * 1024) return `${(size / 1024 / 1024).toFixed(1)} MB`;
  return `${(size / 1024 / 1024 / 1024).toFixed(1)} GB`;
}

function download(item: FileArtifact) {
  openKey.value = '';
  emit('download', item);
}
</script>

<template>
  <div
    v-if="visibleArtifacts.length > 0"
    class="sa-artifacts"
    :class="{ 'sa-artifacts--compact': compact }"
  >
    <article
      v-for="(item, index) in visibleArtifacts"
      :key="artifactKey(item, index)"
      tabindex="0"
      class="sa-artifact"
      role="button"
      @click="emit('preview', item)"
      @keydown.enter.prevent="emit('preview', item)"
      @keydown.space.prevent="emit('preview', item)"
    >
      <span class="sa-artifact__icon" aria-hidden="true">
        <IconifyIcon :icon="iconOf(item)" />
      </span>
      <div class="sa-artifact__main">
        <strong :title="item.name">{{ item.name }}</strong>
        <span :title="item.path">
          {{ item.path }}
          <template v-if="formatBytes(item.size)"> · {{ formatBytes(item.size) }}</template>
        </span>
      </div>
      <div class="sa-artifact__actions">
        <button
          type="button"
          class="sa-artifact__more"
          title="更多操作"
          @click.stop="openKey = openKey === artifactKey(item, index) ? '' : artifactKey(item, index)"
        >
          <IconifyIcon icon="lucide:more-horizontal" />
        </button>
        <div
          v-if="openKey === artifactKey(item, index)"
          class="sa-artifact__menu"
          @click.stop
        >
          <button type="button" @click="download(item)">
            <IconifyIcon icon="lucide:download" />
            <span>下载至本地</span>
          </button>
        </div>
      </div>
    </article>
  </div>
</template>

<style scoped>
.sa-artifacts {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 320px), 1fr));
  gap: 10px;
  max-width: 760px;
}

.sa-artifacts--compact {
  max-width: none;
}

.sa-artifact {
  position: relative;
  display: grid;
  grid-template-columns: 48px minmax(0, 1fr) 34px;
  gap: 12px;
  align-items: center;
  min-height: 76px;
  padding: 12px;
  color: hsl(var(--foreground));
  cursor: pointer;
  background: hsl(var(--background));
  border: 1px solid hsl(var(--border));
  border-radius: 8px;
  box-shadow: 0 8px 26px hsl(0 0% 0% / 0.05);
}

.sa-artifact:hover,
.sa-artifact:focus-visible {
  background: hsl(var(--muted) / 0.42);
  border-color: hsl(var(--primary) / 0.34);
}

.sa-artifact:focus-visible {
  outline: 2px solid hsl(var(--primary) / 0.42);
  outline-offset: 2px;
}

.sa-artifact__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 48px;
  height: 48px;
  font-size: 28px;
  color: hsl(148 65% 36%);
  background: hsl(148 45% 94%);
  border: 1px solid hsl(148 35% 84%);
  border-radius: 7px;
}

.sa-artifact__main {
  display: flex;
  flex-direction: column;
  min-width: 0;
  gap: 4px;
}

.sa-artifact__main strong {
  overflow: hidden;
  font-size: 14px;
  font-weight: 650;
  line-height: 20px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sa-artifact__main span {
  overflow: hidden;
  font-size: 12px;
  line-height: 18px;
  color: hsl(var(--muted-foreground));
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sa-artifact__actions {
  position: relative;
  display: flex;
  justify-content: flex-end;
}

.sa-artifact__more {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  color: hsl(var(--muted-foreground));
  cursor: pointer;
  background: hsl(var(--muted) / 0.55);
  border: 1px solid transparent;
  border-radius: 7px;
}

.sa-artifact__more:hover {
  color: hsl(var(--foreground));
  border-color: hsl(var(--border));
}

.sa-artifact__menu {
  position: absolute;
  top: 38px;
  right: 0;
  z-index: 8;
  min-width: 150px;
  padding: 6px;
  background: hsl(var(--background));
  border: 1px solid hsl(var(--border));
  border-radius: 8px;
  box-shadow: 0 16px 34px hsl(0 0% 0% / 0.14);
}

.sa-artifact__menu button {
  display: flex;
  width: 100%;
  gap: 9px;
  align-items: center;
  min-height: 34px;
  padding: 6px 9px;
  font-size: 13px;
  color: hsl(var(--foreground));
  text-align: left;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: 6px;
}

.sa-artifact__menu button:hover {
  background: hsl(var(--muted) / 0.6);
}

@media (max-width: 640px) {
  .sa-artifact {
    grid-template-columns: 42px minmax(0, 1fr) 32px;
    min-height: 68px;
    padding: 10px;
  }

  .sa-artifact__icon {
    width: 42px;
    height: 42px;
    font-size: 24px;
  }
}
</style>
