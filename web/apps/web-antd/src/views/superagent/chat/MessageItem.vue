<script setup lang="ts">
// 单条消息（Phase 2 对标 ArkClaw）：
// - 用户：右对齐气泡 + 附件 chips + 编辑态（局部 editText）
// - 助手：执行时间线（thinking+工具，见 ExecutionTimeline）→ 计划卡 → markdown/图表分段
//   → 来源 → 截断/错误卡 → footer（hover 渐显：操作 + stats 徽标 + 相对时间戳）
// 业务动作全部 emit 回 index.vue（消息数组/会话状态在那里）。
import type { ChatMsg, FileArtifact } from './types';

import { computed, ref, watch } from 'vue';

import { MarkdownView } from '#/components/markdown-view';

import { Button, Textarea } from 'ant-design-vue';

import ArtifactCards from './ArtifactCards.vue';
import ChartBlock from './ChartBlock.vue';
import { parseSegments } from './chartSegments';
import ExecutionTimeline from './ExecutionTimeline.vue';
import InsightGrid from './InsightGrid.vue';
import MarkdownTableBlock from './MarkdownTableBlock.vue';
import { fmtTime, fmtTokens, normalizeArtifactList, toolSteps } from './message';
import PlanCard from './PlanCard.vue';
import SourceList from './SourceList.vue';
import WeighbillCard from './WeighbillCard.vue';

const props = defineProps<{
  editing: boolean;
  isLast: boolean;
  loading: boolean;
  m: ChatMsg;
  retryable: boolean;
  streaming: boolean;
}>();

const emit = defineEmits<{
  approvePlan: [];
  cancelEdit: [];
  confirmEdit: [text: string];
  confirmWeighbill: [edits: Record<string, any>];
  copy: [];
  feedback: [rating: 'down' | 'up'];
  downloadArtifact: [artifact: FileArtifact];
  openJob: [jobId: string];
  previewArtifact: [artifact: FileArtifact];
  regenerate: [];
  rejectPlan: [];
  startEdit: [];
  trace: [runId?: string];
}>();

// 编辑态文本为本组件局部状态：进入编辑时以消息原文初始化，确认时整体回传。
// immediate：组件可能以 editing=true 首挂（防御编辑态残留场景），否则 editText 停在空串
const editText = ref('');
watch(
  () => props.editing,
  (on) => {
    if (on) editText.value = props.m.content;
  },
  { immediate: true },
);

const backgroundJobs = computed(() =>
  props.m.tools.filter((tool) => tool.backgroundJob && tool.jobId),
);

const fileArtifacts = computed(() =>
  normalizeArtifactList(props.m.tools.flatMap((tool) => tool.artifacts || [])),
);

const contentSegments = computed(() =>
  parseSegments(props.m.content, { streaming: props.streaming }),
);
</script>

<template>
  <div
    class="sa-msg"
    :class="[`sa-msg--${m.role}`, { 'sa-msg--last': isLast }]"
  >
    <div
      class="sa-msg__body"
      :class="{ 'sa-msg__body--editing': editing }"
      :aria-live="m.role === 'assistant' && streaming ? 'polite' : undefined"
    >
      <!-- 角色标签视觉上移除（对标 ArkClaw），读屏保留 -->
      <span class="sa-sr">{{ m.role === 'user' ? '我：' : 'Agent：' }}</span>
      <WeighbillCard
        v-if="m.kind === 'weighbill'"
        :draft="m.draft || {}"
        @confirm="(e) => emit('confirmWeighbill', e)"
      />
      <template v-else>
        <!-- 用户：右对齐气泡；助手：执行时间线 → 计划卡 → markdown 分段 -->
        <template v-if="m.role === 'user'">
          <div v-if="editing" class="sa-msg__edit">
            <Textarea
              v-model:value="editText"
              :auto-size="{ minRows: 1, maxRows: 6 }"
            />
            <div class="sa-msg__edit-btns">
              <Button size="small" type="primary" @click="emit('confirmEdit', editText)">
                确认重发
              </Button>
              <Button size="small" @click="emit('cancelEdit')">取消</Button>
            </div>
          </div>
          <div v-else class="sa-msg__text">{{ m.content }}</div>
          <div v-if="m.attachments && m.attachments.length > 0" class="sa-atts sa-atts--user">
            <span v-for="(a, ai) in m.attachments" :key="ai" class="sa-att">
              📎 {{ a.name }}
            </span>
          </div>
        </template>
        <template v-else>
          <!-- 门槛用过滤后的 toolSteps：纯 yc_record_plan 轮（计划卡单独渲染）不出空时间线 -->
          <ExecutionTimeline
            v-if="m.reasoning || toolSteps(m).length > 0"
            :m="m"
            :streaming="streaming"
            :retryable="retryable"
            @regenerate="emit('regenerate')"
            @trace="(id) => emit('trace', id)"
          />
          <PlanCard
            v-if="m.plan"
            :plan="m.plan"
            @approve="emit('approvePlan')"
            @reject="emit('rejectPlan')"
          />
          <div v-if="m.activeSkill" class="sa-skill-used" :title="m.skillPackage || m.activeSkill">
            <span class="sa-skill-used__label">使用能力</span>
            <span class="sa-skill-used__name">{{ m.activeSkill }}</span>
            <span v-if="m.skillVersion" class="sa-skill-used__version">v{{ m.skillVersion }}</span>
          </div>
          <div v-if="backgroundJobs.length > 0" class="sa-bg-jobs" aria-label="后台任务">
            <button
              v-for="job in backgroundJobs"
              :key="job.jobId"
              type="button"
              class="sa-bg-jobs__item"
              @click="emit('openJob', job.jobId!)"
            >
              <span class="sa-bg-jobs__dot"></span>
              <span class="sa-bg-jobs__text">后台任务</span>
              <code>{{ job.jobId }}</code>
              <span v-if="job.jobStatus" class="sa-bg-jobs__status">{{ job.jobStatus }}</span>
            </button>
          </div>
          <ArtifactCards
            v-if="fileArtifacts.length > 0"
            :artifacts="fileArtifacts"
            @download="(artifact) => emit('downloadArtifact', artifact)"
            @preview="(artifact) => emit('previewArtifact', artifact)"
          />
          <template v-if="m.content">
            <template
              v-for="(seg, si) in contentSegments"
              :key="seg.id || `${seg.type}-${si}`"
            >
              <MarkdownView v-if="seg.type === 'text'" class="sa-md" :content="seg.content!" />
              <h3 v-else-if="seg.type === 'section-title'" class="sa-section-title">
                {{ seg.title }}
              </h3>
              <MarkdownTableBlock
                v-else-if="seg.type === 'table' && seg.table"
                :table="seg.table"
                :streaming="streaming"
              />
              <div v-else-if="seg.type === 'table-loading'" class="sa-table-pending">
                <div class="sa-table-pending__bar">
                  <span class="sa-table-pending__icon">▦</span>
                  <span>{{ seg.title || '表格生成中' }}</span>
                </div>
                <div class="sa-table-pending__grid">
                  <span v-for="n in 12" :key="n"></span>
                </div>
              </div>
              <InsightGrid
                v-else-if="seg.type === 'insight-grid' && seg.insights"
                :insights="seg.insights"
              />
              <ChartBlock v-else-if="seg.type === 'chart'" :option="seg.option!" />
              <div v-else-if="seg.type === 'chart-loading'" class="sa-chart-pending">📊 图表生成中…</div>
            </template>
          </template>
          <span v-if="streaming" class="sa-caret">▋</span>
        </template>
        <SourceList v-if="m.sources && m.sources.length > 0" :sources="m.sources" />
        <!-- 截断/错误：ArkClaw 式边框警示卡 -->
        <div
          v-if="m.finishReason === 'length' || m.finishReason === 'max_steps'"
          class="sa-alert sa-alert--warn"
        >
          <div class="sa-alert__title">⚠ 回答可能被截断</div>
          <div class="sa-alert__body">
            {{ m.finishReason === 'length' ? '已达长度上限' : '已达步数上限' }}
          </div>
        </div>
        <div v-if="m.error" class="sa-alert sa-alert--error" role="alert">
          <div class="sa-alert__title">⚠ 请求出现错误</div>
          <div class="sa-alert__body">{{ m.error }}</div>
          <button
            v-if="m.role === 'assistant' && retryable"
            type="button"
            class="sa-alert__retry"
            @click="emit('regenerate')"
          >
            重试
          </button>
        </div>
        <!-- footer：hover/聚焦渐显（末条常显）——操作按钮 + stats 徽标 + 相对时间戳。
             门槛含 stats/error：纯工具轮（content 为空）也要保住 tokens/费用透明度 -->
        <div
          v-if="!streaming && !editing && (m.content || m.stats || m.error)"
          class="sa-msg__actions"
        >
          <button
            v-if="m.role === 'assistant'"
            type="button"
            class="sa-act"
            :class="{ 'sa-act--active': m.feedback?.rating === 'up' }"
            title="赞"
            @click="emit('feedback', 'up')"
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M7 10v12" /><path d="M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88Z" /></svg>
          </button>
          <button
            v-if="m.role === 'assistant'"
            type="button"
            class="sa-act"
            :class="{ 'sa-act--active': m.feedback?.rating === 'down' }"
            title="踩"
            @click="emit('feedback', 'down')"
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17 14V2" /><path d="M9 18.12 10 14H4.17a2 2 0 0 1-1.92-2.56l2.33-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.76a2 2 0 0 0-1.79 1.11L12 22a3.13 3.13 0 0 1-3-3.88Z" /></svg>
          </button>
          <button v-if="m.content" type="button" class="sa-act" title="复制" @click="emit('copy')">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2" /><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" /></svg>
          </button>
          <button
            v-if="m.role === 'user' && !m.attachments?.length"
            type="button"
            class="sa-act"
            title="编辑"
            :disabled="loading"
            @click="emit('startEdit')"
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21.174 6.812a1 1 0 0 0-3.986-3.987L3.842 16.174a2 2 0 0 0-.5.83l-1.321 4.352a.5.5 0 0 0 .623.622l4.353-1.32a2 2 0 0 0 .83-.497z" /><path d="m15 5 4 4" /></svg>
          </button>
          <button
            v-if="m.role === 'assistant' && retryable"
            type="button"
            class="sa-act"
            title="重新生成"
            :disabled="loading"
            @click="emit('regenerate')"
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8" /><path d="M21 3v5h-5" /><path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16" /><path d="M3 21v-5h5" /></svg>
          </button>
          <span v-if="m.role === 'assistant' && m.stats" class="sa-msg__stat">
            ✓ {{ m.stats.tools }} 工具{{ m.stats.steps > 1 ? ` · ${m.stats.steps} 步` : '' }} · {{ m.stats.secs }}s
            <template v-if="m.usage">
              · {{ fmtTokens(m.usage.total_tokens) }} tokens
              <span v-if="m.usage.cost_usd" class="sa-msg__cost">${{ m.usage.cost_usd < 0.01 ? m.usage.cost_usd.toFixed(4) : m.usage.cost_usd.toFixed(2) }}</span>
            </template>
          </span>
          <span v-if="m.ts" class="sa-msg__ts">{{ fmtTime(m.ts) }}</span>
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
/* 阅读列宽上限（960，对标 ArkClaw）：宽屏不铺满，居中成舒适行宽 */
.sa-msg {
  max-width: 960px;
  padding: 6px 0;
  margin: 0 auto;
}
/* 读屏专用角色前缀（视觉隐藏） */
.sa-sr {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
}
/* 助手消息体：块间距统一 12px（对标 chatkit flex col gap） */
.sa-msg__body {
  display: flex;
  flex-direction: column;
  gap: var(--sa-gap-block, 12px);
  align-items: stretch;
  min-width: 0;
}
/* 用户消息：右对齐气泡列 */
.sa-msg--user {
  display: flex;
  justify-content: flex-end;
}
.sa-msg--user .sa-msg__body {
  gap: 8px;
  align-items: flex-end;
  max-width: 72%;
}
.sa-msg--user .sa-msg__body--editing {
  flex: 1;
  align-items: stretch;
  max-width: 100%;
}
.sa-msg__text {
  padding: 10px 14px;
  font-size: 14px;
  line-height: 24px;
  word-break: break-word;
  white-space: pre-wrap;
  background: hsl(var(--primary) / 0.06);
  border-radius: var(--sa-r-s, 8px);
}
.sa-atts--user {
  justify-content: flex-end;
}
.sa-chart-pending {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 120px;
  font-size: 14px;
  color: var(--sa-text-2, hsl(var(--foreground) / 0.5));
  border: 1px dashed var(--sa-border, hsl(var(--border)));
  border-radius: var(--sa-r-m, 12px);
}
.sa-section-title {
  display: flex;
  gap: 8px;
  align-items: center;
  margin: 8px 0 0;
  font-size: 18px;
  font-weight: 650;
  line-height: 28px;
  color: var(--sa-text-1, hsl(var(--foreground)));
  letter-spacing: 0;
}
.sa-section-title::before {
  display: block;
  flex: 0 0 auto;
  width: 3px;
  height: 18px;
  content: '';
  background: hsl(var(--primary) / 0.45);
  border-radius: 99px;
}
.sa-table-pending {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-height: 134px;
  padding: 10px 12px 12px;
  border: 1px dashed var(--sa-border, hsl(var(--border)));
  border-radius: 8px;
}
.sa-table-pending__bar {
  display: flex;
  gap: 7px;
  align-items: center;
  font-size: 13px;
  font-weight: 600;
  line-height: 20px;
  color: var(--sa-text-2, hsl(var(--muted-foreground)));
}
.sa-table-pending__icon {
  color: hsl(var(--primary));
}
.sa-table-pending__grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 7px;
}
.sa-table-pending__grid span {
  height: 18px;
  overflow: hidden;
  background: hsl(var(--foreground) / 0.055);
  border-radius: 4px;
}
.sa-skill-used {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
  align-self: flex-start;
  max-width: 100%;
  padding: 4px 8px;
  font-size: 12px;
  line-height: 18px;
  color: hsl(var(--muted-foreground));
  background: hsl(var(--muted) / 0.5);
  border: 1px solid hsl(var(--border));
  border-radius: 8px;
}
.sa-skill-used__label {
  color: hsl(var(--muted-foreground));
}
.sa-skill-used__name {
  max-width: min(420px, 70vw);
  overflow: hidden;
  font-weight: 600;
  color: hsl(var(--foreground) / 0.78);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sa-skill-used__version {
  color: hsl(var(--muted-foreground));
}
.sa-bg-jobs {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 8px 0 2px;
}
.sa-bg-jobs__item {
  display: inline-flex;
  max-width: 100%;
  gap: 7px;
  align-items: center;
  min-height: 28px;
  padding: 4px 9px;
  font-size: 12px;
  color: hsl(var(--foreground));
  cursor: pointer;
  background: hsl(var(--muted) / 0.55);
  border: 1px solid hsl(var(--border));
  border-radius: 7px;
}
.sa-bg-jobs__item:hover {
  color: hsl(var(--primary));
  border-color: hsl(var(--primary) / 0.55);
}
.sa-bg-jobs__dot {
  width: 7px;
  height: 7px;
  background: hsl(var(--primary));
  border-radius: 999px;
}
.sa-bg-jobs__text,
.sa-bg-jobs__status {
  flex: 0 0 auto;
}
.sa-bg-jobs code {
  max-width: 170px;
  overflow: hidden;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  color: hsl(var(--muted-foreground));
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sa-bg-jobs__status {
  color: hsl(var(--muted-foreground));
}
/* 截断/错误警示卡（ArkClaw 式：边框卡 + 标题行 + 正文 + 右下重试） */
.sa-alert {
  position: relative;
  align-self: stretch;
  padding: 10px 14px;
  border-radius: var(--sa-r-m, 12px);
}
.sa-alert--error {
  background: hsl(var(--destructive, 0 70% 50%) / 0.04);
  border: 1px solid hsl(var(--destructive, 0 70% 50%) / 0.25);
}
.sa-alert--warn {
  background: hsl(38 90% 50% / 0.06);
  border: 1px solid hsl(38 90% 45% / 0.3);
}
.sa-alert__title {
  font-size: 13px;
  font-weight: 600;
}
.sa-alert--error .sa-alert__title {
  color: hsl(var(--destructive, 0 70% 45%));
}
.sa-alert--warn .sa-alert__title {
  color: hsl(38 90% 32%);
}
.sa-alert__body {
  margin-top: 2px;
  font-size: 12.5px;
  color: var(--sa-text-2, hsl(var(--muted-foreground)));
  word-break: break-word;
}
/* 给右下角绝对定位的重试按钮留白，长错误文本尾行不与按钮叠印 */
.sa-alert--error .sa-alert__body {
  padding-right: 72px;
}
.sa-alert__retry {
  position: absolute;
  right: 10px;
  bottom: 8px;
  padding: 2px 12px;
  font-size: 12px;
  color: hsl(var(--destructive, 0 70% 45%));
  cursor: pointer;
  background: none;
  border: 1px solid hsl(var(--destructive, 0 70% 50%) / 0.4);
  border-radius: var(--sa-r-s, 8px);
}
.sa-alert__retry:hover {
  background: hsl(var(--destructive, 0 70% 50%) / 0.08);
}
/* footer 操作行：hover/键盘聚焦渐显，末条常显（对标 ArkClaw 200ms 渐显） */
.sa-msg__actions {
  display: flex;
  flex-wrap: wrap; /* 窄屏 stats+时间戳 换行，不许在 28px 定高里垂直溢出叠印 */
  align-items: center;
  gap: 4px;
  min-height: 28px;
  opacity: 0;
  transition: opacity 0.2s;
}
.sa-msg:hover .sa-msg__actions,
.sa-msg:focus-within .sa-msg__actions,
.sa-msg--last .sa-msg__actions {
  opacity: 1;
}
@media (prefers-reduced-motion: reduce) {
  .sa-msg__actions {
    transition: none;
  }
}
.sa-act {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  color: var(--sa-text-2, hsl(var(--muted-foreground)));
  cursor: pointer;
  background: none;
  border: 1px solid transparent;
  border-radius: 6px;
  transition: color 0.15s, background 0.15s, border-color 0.15s;
}
.sa-act:hover {
  color: var(--sa-text-1, hsl(var(--foreground)));
  background: var(--sa-sunk, hsl(var(--accent)));
}
/* D2 中性强调：选中态用黑灰，不再蓝 */
.sa-act--active {
  color: var(--sa-accent, hsl(var(--foreground)));
  background: hsl(var(--foreground) / 0.08);
  border-color: hsl(var(--foreground) / 0.25);
}
.sa-act:disabled {
  cursor: not-allowed;
  opacity: 0.4;
}
/* stats 徽标（透明度优势保留）：footer 行内，随行渐显 */
.sa-msg__stat {
  margin-left: 6px;
  font-size: 11.5px;
  color: var(--sa-text-2, hsl(var(--muted-foreground)));
  letter-spacing: 0.01em;
}
.sa-msg__cost {
  margin-left: 2px;
  opacity: 0.7;
}
.sa-msg__ts {
  margin-left: auto;
  font-size: 12px;
  color: var(--sa-text-3, hsl(var(--muted-foreground)));
}
.sa-msg--user .sa-msg__actions {
  align-self: flex-end;
}
.sa-msg--user .sa-msg__ts {
  margin-left: 6px;
}
.sa-msg__edit {
  display: flex;
  flex-direction: column;
  gap: 6px;
  width: 100%;
}
.sa-msg__edit-btns {
  display: flex;
  gap: 6px;
  justify-content: flex-end;
}
.sa-caret {
  margin-left: 1px;
}
/* a11y：尊重 prefers-reduced-motion，仅在允许动效时闪烁光标 */
@media (prefers-reduced-motion: no-preference) {
  .sa-caret {
    animation: sa-blink 1s steps(2) infinite;
  }
}
@keyframes sa-blink {
  50% {
    opacity: 0;
  }
}
/* 表格/代码块样式在 MarkdownView（全局，两端共享）；行内 code/链接/表格/代码块的
   本页微调在 tokens.css（MarkdownView 根节点 display:contents，scoped :deep 打不进去） */
@media (max-width: 640px) {
  .sa-msg--user .sa-msg__body {
    max-width: 88%;
  }
}
</style>
