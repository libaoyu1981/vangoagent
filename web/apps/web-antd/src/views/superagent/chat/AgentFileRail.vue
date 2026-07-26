<script setup lang="ts">
import type { AgentFileRef } from './types';

import { ref } from 'vue';

import { IconifyIcon } from '@vben/icons';

import { fileIcon, formatBytes } from './fileTypes';

defineProps<{
  artifacts: AgentFileRef[];
  selectedId?: string;
  uploads: AgentFileRef[];
}>();

const emit = defineEmits<{
  download: [file: AgentFileRef];
  preview: [file: AgentFileRef];
}>();

const artifactsOpen = ref(true);
const uploadsOpen = ref(true);

function statusText(file: AgentFileRef) {
  if (file.status === 'attached') return '已附加';
  if (file.status === 'pending') return '待发送';
  if (file.status === 'missing_download_url') return '不可下载';
  if (!file.previewable && file.downloadable) return '仅下载';
  if (file.previewable) return '可预览';
  return '暂不可预览';
}
</script>

<template>
  <aside class="afr" aria-label="文件区">
    <section class="afr__section">
      <button type="button" class="afr__section-head" @click="artifactsOpen = !artifactsOpen">
        <span>生成产物</span>
        <small>{{ artifacts.length }}</small>
        <IconifyIcon :icon="artifactsOpen ? 'lucide:chevron-up' : 'lucide:chevron-down'" />
      </button>
      <div v-if="artifactsOpen" class="afr__list">
        <article
          v-for="file in artifacts"
          :key="file.id"
          tabindex="0"
          class="afr__file"
          :class="{ 'afr__file--active': file.id === selectedId }"
          role="button"
          @click="emit('preview', file)"
          @keydown.enter.prevent="emit('preview', file)"
          @keydown.space.prevent="emit('preview', file)"
        >
          <span class="afr__icon" aria-hidden="true">
            <IconifyIcon :icon="fileIcon(file)" />
          </span>
          <span class="afr__main">
            <strong :title="file.name">{{ file.name }}</strong>
            <span :title="file.displayPath">{{ file.displayPath }}</span>
            <em>{{ [formatBytes(file.size), statusText(file)].filter(Boolean).join(' · ') }}</em>
          </span>
          <span class="afr__actions" @click.stop>
            <button
              type="button"
              title="下载"
              :disabled="!file.downloadable"
              @click="emit('download', file)"
            >
              <IconifyIcon icon="lucide:download" />
            </button>
          </span>
        </article>
        <div v-if="artifacts.length === 0" class="afr__empty">
          <IconifyIcon icon="lucide:file-output" />
          <span>暂无内容</span>
        </div>
      </div>
    </section>

    <section class="afr__section">
      <button type="button" class="afr__section-head" @click="uploadsOpen = !uploadsOpen">
        <span>上传文件</span>
        <small>{{ uploads.length }}</small>
        <IconifyIcon :icon="uploadsOpen ? 'lucide:chevron-up' : 'lucide:chevron-down'" />
      </button>
      <div v-if="uploadsOpen" class="afr__list afr__list--uploads">
        <article
          v-for="file in uploads"
          :key="file.id"
          tabindex="0"
          class="afr__file"
          :class="{ 'afr__file--active': file.id === selectedId }"
          role="button"
          @click="emit('preview', file)"
          @keydown.enter.prevent="emit('preview', file)"
          @keydown.space.prevent="emit('preview', file)"
        >
          <span class="afr__icon afr__icon--upload" aria-hidden="true">
            <IconifyIcon :icon="fileIcon(file)" />
          </span>
          <span class="afr__main">
            <strong :title="file.name">{{ file.name }}</strong>
            <span :title="file.displayPath">{{ file.displayPath }}</span>
            <em>{{ statusText(file) }}</em>
          </span>
        </article>
        <div v-if="uploads.length === 0" class="afr__empty">
          <IconifyIcon icon="lucide:folder-open" />
          <span>暂无内容</span>
        </div>
      </div>
    </section>
  </aside>
</template>

<style scoped>
.afr {
  display: flex;
  flex: 0 0 360px;
  flex-direction: column;
  gap: 16px;
  min-width: 320px;
  max-width: 390px;
  min-height: 0;
  padding: 24px 18px;
  overflow: auto;
  background: hsl(var(--background));
  border-left: 1px solid hsl(var(--border));
}

.afr__section {
  overflow: hidden;
  border: 1px solid hsl(var(--border));
  border-radius: 8px;
}

.afr__section-head {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  gap: 8px;
  align-items: center;
  width: 100%;
  min-height: 48px;
  padding: 0 14px;
  color: hsl(var(--foreground));
  text-align: left;
  cursor: pointer;
  background: hsl(var(--background));
  border: 0;
}

.afr__section-head span {
  overflow: hidden;
  font-size: 16px;
  font-weight: 650;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.afr__section-head small {
  min-width: 24px;
  padding: 1px 7px;
  font-size: 12px;
  line-height: 18px;
  color: hsl(var(--muted-foreground));
  text-align: center;
  background: hsl(var(--muted) / 0.72);
  border-radius: 999px;
}

.afr__list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 14px 14px;
}

.afr__list--uploads {
  min-height: 180px;
}

.afr__file {
  display: grid;
  grid-template-columns: 38px minmax(0, 1fr) 30px;
  gap: 10px;
  align-items: center;
  width: 100%;
  min-height: 64px;
  padding: 8px;
  color: hsl(var(--foreground));
  text-align: left;
  cursor: pointer;
  background: transparent;
  border: 1px solid hsl(var(--border));
  border-radius: 8px;
}

.afr__file:hover,
.afr__file--active {
  background: hsl(var(--muted) / 0.46);
  border-color: hsl(var(--primary) / 0.32);
}

.afr__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 38px;
  height: 38px;
  font-size: 22px;
  color: hsl(150 64% 35%);
  background: hsl(150 48% 94%);
  border: 1px solid hsl(150 38% 84%);
  border-radius: 7px;
}

.afr__icon--upload {
  color: hsl(217 74% 45%);
  background: hsl(217 76% 96%);
  border-color: hsl(217 58% 87%);
}

.afr__main {
  display: flex;
  flex-direction: column;
  min-width: 0;
  gap: 1px;
}

.afr__main strong,
.afr__main span,
.afr__main em {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.afr__main strong {
  font-size: 13px;
  font-style: normal;
  font-weight: 650;
  line-height: 19px;
}

.afr__main span,
.afr__main em {
  font-size: 12px;
  line-height: 17px;
  color: hsl(var(--muted-foreground));
}

.afr__main em {
  font-style: normal;
}

.afr__actions {
  display: flex;
  justify-content: flex-end;
}

.afr__actions button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  color: hsl(var(--muted-foreground));
  cursor: pointer;
  background: transparent;
  border: 1px solid transparent;
  border-radius: 7px;
}

.afr__actions button:hover {
  color: hsl(var(--foreground));
  background: hsl(var(--background));
  border-color: hsl(var(--border));
}

.afr__actions button:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}

.afr__empty {
  display: flex;
  flex-direction: column;
  gap: 8px;
  align-items: center;
  justify-content: center;
  min-height: 120px;
  color: hsl(var(--muted-foreground));
  font-size: 13px;
}

.afr__empty svg {
  font-size: 24px;
}

@media (max-width: 1180px) {
  .afr {
    position: fixed;
    top: 0;
    right: 0;
    bottom: 0;
    z-index: 44;
    width: min(390px, 100vw);
    max-width: none;
    box-shadow: -18px 0 38px hsl(0 0% 0% / 0.16);
  }
}
</style>
