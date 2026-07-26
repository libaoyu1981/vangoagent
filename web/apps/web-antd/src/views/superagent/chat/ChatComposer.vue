<script setup lang="ts">
// 输入区（Phase 3 对标 ArkClaw 两行卡片）：
//   上行 textarea（无边框，1-6 行自适应）+ 空输入时 placeholder 轮播 guideItems + Tab 补全；
//   下行工具条：附件 + 档案选择器（多档案才显示）｜ 圆形发送（黑）↔ 停止（红）按钮。
// 卡片下方：空会话引导 pills + 免责声明。业务逻辑都在 index.vue，本组件只管输入交互与 IME 保护。
import type { AgentProfile, GuideItem } from './types';

import { computed, onMounted, onUnmounted, ref } from 'vue';

import { IconifyIcon } from '@vben/icons';

import { Select, Textarea, Upload } from 'ant-design-vue';

import { useMediaQuery } from '@vueuse/core';

const props = defineProps<{
  beforeUpload: (file: File) => boolean | Promise<boolean>;
  canSend: boolean;
  guideItems: GuideItem[];
  loading: boolean;
  pending: { chars: number; name: string; text: string }[];
  profiles: AgentProfile[];
  project: string;
  showPills: boolean;
}>();

const emit = defineEmits<{
  removePending: [index: number];
  send: [];
  stop: [];
  suggest: [prompt: string];
}>();

const input = defineModel<string>({ required: true });
// Agent 档案选择（''=项目默认）；多档案时才出下拉，改值即生效于后续请求头
const profileKey = defineModel<string>('profileKey', { default: '' });

const taRef = ref<any>(null);
const focused = ref(false);
function focus() {
  taRef.value?.focus?.();
}
// index.vue 的引用、pill 填入等动作仍可通过 expose 聚焦输入框
defineExpose({ focus });

// ---- Tab 建议补全：空输入时 placeholder 每 4s 轮播当前 Agent 的引导语，按 Tab 填入 ----
const ROTATE_MS = 4000;
const phIndex = ref(0);
let phTimer: null | ReturnType<typeof setInterval> = null;
onMounted(() => {
  phTimer = setInterval(() => {
    phIndex.value += 1;
  }, ROTATE_MS);
});
onUnmounted(() => {
  if (phTimer) clearInterval(phTimer);
});

const suggestion = computed(() => {
  if (props.guideItems.length === 0) return '';
  return props.guideItems[phIndex.value % props.guideItems.length]?.prompt ?? '';
});
// 窄屏 chip 被 CSS 隐藏，行为同步关闭：affordance 与行为保持一致
const isNarrow = useMediaQuery('(max-width: 640px)');
const showTabHint = computed(
  () =>
    !isNarrow.value &&
    !input.value &&
    !props.loading &&
    suggestion.value.length > 0,
);
const placeholder = computed(() =>
  showTabHint.value ? '' : '输入问题，Enter 发送，Shift+Enter 换行',
);

const profileOptions = computed(() => [
  { label: '默认 Agent', value: '' },
  ...props.profiles.map((p) => ({ label: p.name || p.key, value: p.key })),
]);

function onKeydown(e: KeyboardEvent) {
  // 中文输入法组词中按 Enter 是「选词」，不应触发发送（isComposing / keyCode 229）
  if (e.isComposing || e.keyCode === 229) return;
  if (e.key === 'Tab' && !e.shiftKey && showTabHint.value) {
    // Tab 补全：把当前轮播建议填入。非空输入不劫持；Shift+Tab（反向焦点导航）永不劫持
    e.preventDefault();
    input.value = suggestion.value;
    return;
  }
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    emit('send');
  }
}
</script>

<template>
  <footer class="sa-composer" :class="{ 'sa-composer--home': showPills }">
    <div v-if="pending.length > 0" class="sa-atts sa-atts--compose">
      <span v-for="(a, ai) in pending" :key="ai" class="sa-att">
        📎 {{ a.name }}
        <button
          type="button"
          class="sa-att__del"
          aria-label="移除附件"
          @click="emit('removePending', ai)"
        >
          ×
        </button>
      </span>
    </div>

    <div class="sa-composer__card" :class="{ 'sa-composer__card--focus': focused }">
      <Textarea
        ref="taRef"
        v-model:value="input"
        class="sa-composer__ta"
        :bordered="false"
        :auto-size="{ minRows: 1, maxRows: 6 }"
        :placeholder="placeholder"
        @keydown="onKeydown"
        @focus="focused = true"
        @blur="focused = false"
      />
      <div v-if="showTabHint" class="sa-composer__ghost" aria-hidden="true">
        <span class="sa-composer__ghost-text">{{ suggestion }}</span>
        <span class="sa-composer__tabhint">Tab 输入 →</span>
      </div>
      <div class="sa-composer__bar">
        <div class="sa-composer__left">
          <Upload
            :before-upload="beforeUpload"
            :show-upload-list="false"
            :accept="
              project === 'yanchang'
                ? 'image/*,.txt,.md,.csv,.pdf,.docx'
                : '.txt,.md,.csv,.pdf,.docx,.json'
            "
            multiple
          >
            <button
              type="button"
              class="sa-composer__tool"
              :aria-label="project === 'yanchang' ? '上传磅单图片或文档' : '上传附件'"
              :title="
                project === 'yanchang'
                  ? '上传磅单图片（自动识别入库）或文档'
                  : '上传附件（txt/md/csv/pdf/docx）'
              "
            >
              <IconifyIcon icon="lucide:paperclip" />
            </button>
          </Upload>
          <Select
            v-if="profiles.length > 0"
            v-model:value="profileKey"
            class="sa-composer__profile"
            size="small"
            :bordered="false"
            :options="profileOptions"
            :dropdown-match-select-width="false"
            title="选择 Agent 档案"
          />
        </div>
        <div class="sa-composer__right">
          <button
            v-if="loading"
            type="button"
            class="sa-composer__send sa-composer__send--stop"
            aria-label="停止生成"
            title="停止生成"
            @click="emit('stop')"
          >
            <IconifyIcon icon="lucide:square" />
          </button>
          <button
            v-else
            type="button"
            class="sa-composer__send"
            :disabled="!canSend"
            aria-label="发送"
            title="发送（Enter）"
            @click="emit('send')"
          >
            <IconifyIcon icon="lucide:arrow-up" />
          </button>
        </div>
      </div>
    </div>

    <div v-if="showPills" class="sa-quick-actions">
      <button
        v-for="item in guideItems"
        :key="item.prompt"
        type="button"
        class="sa-quick-actions__pill"
        @click="emit('suggest', item.prompt)"
      >
        <IconifyIcon :icon="item.icon" class="sa-quick-actions__icon" />
        {{ item.title }}
      </button>
    </div>

    <div class="sa-composer__disclaimer">内容由 AI 生成，仅供参考 · VangoAgent</div>
  </footer>
</template>

<style scoped>
.sa-composer {
  display: flex;
  flex-direction: column;
  gap: 8px;
  width: 100%;
  max-width: 960px;
  padding-top: 8px;
  margin: 0 auto;
}

.sa-composer--home {
  gap: 10px;
  max-width: 1080px;
  padding-top: 0;
}
/* 两行式输入卡片（ArkClaw：surface + 大圆角 + 细边框，focus 加深 + 轻投影） */
.sa-composer__card {
  position: relative;
  isolation: isolate;
  background: var(--sa-surface, hsl(var(--card)));
  border: 1px solid var(--sa-border-strong, hsl(var(--border)));
  border-radius: var(--sa-r-l, 16px);
  transition: border-color 0.15s, box-shadow 0.15s;
}
.sa-composer__card::before {
  position: absolute;
  inset: -1px;
  z-index: 0;
  padding: 1px;
  pointer-events: none;
  content: '';
  background: linear-gradient(
    115deg,
    hsl(355 100% 78%),
    hsl(219 100% 72%),
    hsl(282 84% 76%),
    hsl(355 100% 78%)
  );
  background-size: 260% 260%;
  border-radius: inherit;
  opacity: 0;
  transition: opacity 0.18s ease;
  animation: sa-composer-border-flow 3.4s linear infinite paused;
  -webkit-mask:
    linear-gradient(#000 0 0) content-box,
    linear-gradient(#000 0 0);
  -webkit-mask-composite: xor;
  mask:
    linear-gradient(#000 0 0) content-box,
    linear-gradient(#000 0 0);
  mask-composite: exclude;
}
.sa-composer__card > * {
  position: relative;
  z-index: 1;
}
.sa-composer__card--focus {
  border-color: transparent;
  box-shadow:
    0 10px 26px hsl(220 60% 28% / 0.08),
    0 0 0 1px hsl(220 100% 82% / 0.2);
}
.sa-composer__card--focus::before {
  opacity: 1;
  animation-play-state: running;
}
.sa-composer__card :deep(.ant-input) {
  padding: 12px 96px 4px 14px; /* 右侧给 Tab 提示 chip 留位 */
  font-size: 15px;
  line-height: 24px;
  resize: none;
  background: transparent;
  border-color: transparent !important;
  outline: none !important;
  box-shadow: none !important;
}

.sa-composer__ghost {
  position: absolute;
  top: 12px;
  right: 14px;
  left: 14px;
  z-index: 2;
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  font-size: 15px;
  line-height: 24px;
  color: var(--sa-text-3, hsl(var(--muted-foreground)));
  pointer-events: none;
}

.sa-composer__ghost-text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sa-composer__card :deep(.ant-input:focus),
.sa-composer__card :deep(.ant-input:focus-visible),
.sa-composer__card :deep(.ant-input-focused) {
  border-color: transparent !important;
  outline: none !important;
  box-shadow: none !important;
}
@keyframes sa-composer-border-flow {
  0% {
    background-position: 0% 50%;
  }
  100% {
    background-position: 260% 50%;
  }
}
.sa-composer__tabhint {
  flex: 0 0 auto;
  padding: 1px 8px;
  font-size: 12px;
  line-height: 20px;
  color: var(--sa-text-3, hsl(var(--muted-foreground)));
  border: 1px solid var(--sa-border, hsl(var(--border)));
  border-radius: 999px;
}
.sa-composer__bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 2px 8px 8px 10px;
}
.sa-composer__left {
  display: flex;
  gap: 4px;
  align-items: center;
}
.sa-composer__tool {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  font-size: 16px;
  color: var(--sa-text-2, hsl(var(--muted-foreground)));
  cursor: pointer;
  background: none;
  border: none;
  border-radius: var(--sa-r-s, 8px);
  transition: color 0.15s, background 0.15s;
}
.sa-composer__tool:hover {
  color: var(--sa-text-1, hsl(var(--foreground)));
  background: var(--sa-sunk, hsl(var(--muted)));
}
.sa-composer__profile {
  min-width: 96px;
  font-size: 13px;
}
.sa-composer__profile :deep(.ant-select-selection-item) {
  color: var(--sa-text-2, hsl(var(--muted-foreground)));
}
/* 圆形发送（D2 中性黑）↔ 停止（语义红）按钮，原位切换 */
.sa-composer__send {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  font-size: 16px;
  color: var(--sa-accent-fg, hsl(var(--background)));
  cursor: pointer;
  background: var(--sa-accent, hsl(var(--foreground)));
  border: none;
  border-radius: 50%;
  transition: background 0.15s, opacity 0.15s;
}
.sa-composer__send:hover:not(:disabled) {
  opacity: 0.85;
}
.sa-composer__send:disabled {
  cursor: not-allowed;
  background: hsl(var(--foreground) / 0.18);
}
.sa-composer__send--stop {
  font-size: 13px;
  background: hsl(var(--destructive, 0 70% 50%));
}
.sa-composer__send--stop:hover {
  opacity: 0.88;
}
.sa-quick-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 8px;
}
.sa-quick-actions__pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 14px;
  font-size: 13px;
  font-weight: 500;
  color: var(--sa-text-1, hsl(var(--foreground)));
  cursor: pointer;
  background: var(--sa-surface, hsl(var(--card)));
  border: 1px solid var(--sa-border, hsl(var(--border)));
  border-radius: 999px;
  transition:
    border-color 0.16s ease,
    background 0.16s ease;
}
.sa-quick-actions__pill:hover {
  background: var(--sa-sunk, hsl(var(--muted)));
  border-color: var(--sa-border-strong, hsl(var(--border)));
}
.sa-quick-actions__icon {
  width: 14px;
  height: 14px;
  color: var(--sa-text-2, hsl(var(--muted-foreground)));
}
.sa-composer__disclaimer {
  font-size: 12px;
  color: var(--sa-text-3, hsl(var(--muted-foreground)));
  text-align: center;
}

.sa-composer--home .sa-composer__card {
  min-height: 218px;
  border-color: hsl(238 100% 89% / 0.88);
  border-radius: 28px;
}

.sa-composer--home .sa-composer__card::before {
  background: linear-gradient(
    112deg,
    hsl(221 100% 84%),
    hsl(346 100% 86%),
    hsl(222 100% 84%)
  );
  opacity: 1;
  animation: none;
}

.sa-composer--home .sa-composer__card--focus::before {
  animation: sa-composer-border-flow 4.2s linear infinite;
}

.sa-composer--home .sa-composer__card--focus {
  box-shadow:
    0 18px 42px hsl(223 68% 50% / 0.08),
    0 0 0 1px hsl(222 100% 86% / 0.16);
}

.sa-composer--home .sa-composer__card :deep(.ant-input) {
  min-height: 138px !important;
  padding: 31px 26px 8px;
  font-size: 20px;
  line-height: 32px;
}

.sa-composer--home .sa-composer__ghost {
  top: 31px;
  right: 26px;
  left: 26px;
  gap: 8px;
  font-size: 20px;
  line-height: 32px;
}

.sa-composer--home .sa-composer__tabhint {
  padding: 1px 8px;
  font-size: 14px;
  line-height: 22px;
  border-color: hsl(var(--foreground) / 0.16);
}

.sa-composer--home .sa-composer__bar {
  padding: 0 24px 22px 26px;
}

.sa-composer--home .sa-composer__left {
  gap: 16px;
}

.sa-composer--home .sa-composer__tool {
  width: 34px;
  height: 34px;
  font-size: 21px;
}

.sa-composer--home .sa-composer__profile {
  min-width: 136px;
  font-size: 16px;
}

.sa-composer--home .sa-composer__profile :deep(.ant-select-selection-item) {
  color: hsl(var(--foreground));
}

.sa-composer--home .sa-composer__send {
  width: 44px;
  height: 44px;
  font-size: 19px;
}

.sa-composer--home .sa-quick-actions {
  gap: 14px;
  margin-top: 45px;
}

.sa-composer--home .sa-quick-actions__pill {
  min-height: 56px;
  padding: 0 22px;
  font-size: 18px;
  font-weight: 400;
  border-color: hsl(var(--foreground) / 0.14);
  border-radius: 999px;
}

.sa-composer--home .sa-quick-actions__icon {
  width: 20px;
  height: 20px;
}

.sa-composer--home .sa-composer__disclaimer {
  margin-top: -2px;
  font-size: 14px;
}

@media (max-width: 640px) {
  .sa-composer__card :deep(.ant-input) {
    padding-right: 14px; /* 窄屏收起 Tab 提示 */
  }
  .sa-composer__ghost {
    display: none;
  }

  .sa-composer--home .sa-composer__card {
    min-height: 148px;
    border-radius: 18px;
  }

  .sa-composer--home .sa-composer__card :deep(.ant-input) {
    min-height: 78px !important;
    padding: 18px 16px 6px;
    font-size: 16px;
    line-height: 25px;
  }

  .sa-composer--home .sa-composer__bar {
    padding: 0 12px 12px 14px;
  }

  .sa-composer--home .sa-quick-actions__pill {
    min-height: 38px;
    padding: 0 14px;
    font-size: 13px;
  }
}
</style>
