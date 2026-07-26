<script setup lang="ts">
// 装配层（Phase 1 拆分后）：路由/项目状态 + 组合式接线 + 业务动作，展示全部下沉到子组件——
// ChatHeader（顶栏）/ MessageThread（滚动容器）/ MessageItem（单条消息）/
// WelcomeSection（空态）/ ChatComposer（输入区）/ ConversationSidebar（会话栏）。
// 领域类型见 ./types.ts；SSE 流式见 ./useChatStream.ts；会话列表见 ./useConversations.ts。
import type { ControlView } from '../control/controlLabels';
import type { AgentFileRef, ChatMsg, FileArtifact } from './types';

import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import { useBreakpoints, useStorage } from '@vueuse/core';
// 本应用无 antd 组件自动解析器（a-* 标签不会被解析），组件必须显式导入
import { Drawer, message } from 'ant-design-vue';

import { agentControlPath } from '#/config/agent-web';

import { controlViewPath } from '../control/controlRoutes';
import AgentFileRail from './AgentFileRail.vue';
import { apiJson, submitFeedback } from './api';
import BackgroundJobsPage from './BackgroundJobsPage.vue';
import { downloadArtifactBlob } from './artifactDownload';
import ChatComposer from './ChatComposer.vue';
import ChatHeader from './ChatHeader.vue';
import ConversationSidebar from './ConversationSidebar.vue';
import FileCenterPage from './FileCenterPage.vue';
import FilePreviewPane from './FilePreviewPane.vue';
import { artifactToAgentFile } from './fileTypes';
import { nowIso, uid } from './message';
import MessageItem from './MessageItem.vue';
import MessageThread from './MessageThread.vue';
import SkillCenterPage from './SkillCenterPage.vue';
import TaskSearchModal from './TaskSearchModal.vue';
import TasksPage from './TasksPage.vue';
import { useAuth } from './useAuth';
import { useChatStream } from './useChatStream';
import { useConversations } from './useConversations';
import { useAgentFiles } from './useAgentFiles';
import { useProjectProfile } from './useProjectProfile';
import WelcomeSection from './WelcomeSection.vue';

import './tokens.css';

const route = useRoute();
const router = useRouter();

// 令牌自愈组合式在 ./useAuth.ts
const { authedFetch, ensureAccessToken, handleAuthExpired, refreshAccessToken } =
  useAuth();

const messages = ref<ChatMsg[]>([]);
const input = ref('');
const loading = ref(false);
const threadId = ref<string | undefined>();
const editingIndex = ref(-1);
const isMobile = useBreakpoints({ mobile: 640 }).smaller('mobile');
const navOpen = ref(false); // 移动端会话抽屉
const sidebarCollapsed = useStorage('sa-sidebar-collapsed-v3', false); // 桌面折叠侧栏（持久化）
const taskPanelOpen = ref(false); // ArkClaw 风格任务面板：默认收起
const quote = reactive({ text: '', visible: false, x: 0, y: 0 }); // 划词引用浮标
const activeView = ref<'chat' | 'files' | 'jobs' | 'skills' | 'tasks'>('chat');
const taskSearchOpen = ref(false);
const backgroundJobFocusId = ref('');
const pending = ref<{ chars: number; name: string; text: string }[]>([]); // 待发送附件
const selectedFile = ref<AgentFileRef | null>(null);

const threadRef = ref<InstanceType<typeof MessageThread> | null>(null);
const composerRef = ref<InstanceType<typeof ChatComposer> | null>(null);
function listEl(): HTMLElement | null {
  return (threadRef.value?.el ?? null) as HTMLElement | null;
}

// 项目/档案：状态·派生元数据·路由同步·档案加载见 ./useProjectProfile.ts
const {
  applyRouteFilters,
  availableProfiles,
  guideItems,
  loadProfiles,
  migrateDefaultProject,
  profileKey,
  project,
  projectHeadline,
  projectLogo,
  projectSub,
  projectVersion,
} = useProjectProfile({ authedFetch, route });

// 会话 REST（走 /v1，不用 requestClient：它前缀 /admin-api 指向 yudao；authedFetch 补 401 自愈）
function api(path: string, opts: RequestInit = {}) {
  return apiJson(authedFetch, path, project.value, profileKey.value, opts);
}

// 会话列表：状态·加载/打开/删除/重命名/置顶见 ./useConversations.ts
const {
  clearConversationHistory,
  conversations,
  deleteConversation,
  loadConversations,
  onOpenConv,
  pinConversation,
  renameConversation,
} = useConversations({
  api,
  loading,
  messages,
  navOpen,
  newChat,
  scrollBottom,
  threadId,
});

// 流式对话心脏（SSE/runTurn/stop/本轮统计）见 ./useChatStream.ts
const { lastTurnStats, runTurn, stop } = useChatStream({
  autoScroll,
  ensureAccessToken,
  handleAuthExpired,
  loadConversations,
  loading,
  messages,
  profileKey,
  project,
  refreshAccessToken,
  scrollBottom,
  threadId,
});

const { artifactFiles, uploadFiles } = useAgentFiles(messages, pending);

function useSuggestion(t: string) {
  activeView.value = 'chat';
  input.value = t;
  navOpen.value = false;
  nextTick(() => composerRef.value?.focus?.());
}

// 定时任务结果会话（task:{job_id}）本质是普通会话：直接切 threadId 打开，并刷新侧栏列表
function openTaskConversation(convId: string, title: string) {
  activeView.value = 'chat';
  onOpenConv({ id: convId, title } as any);
  loadConversations();
}

function openConversationFromSidebar(conv: any) {
  activeView.value = 'chat';
  onOpenConv(conv);
}

function startNewChat() {
  activeView.value = 'chat';
  newChat();
}

function openTasksPage() {
  activeView.value = 'tasks';
  navOpen.value = false;
}

function openBackgroundJobs(jobId = '') {
  activeView.value = 'jobs';
  backgroundJobFocusId.value = jobId || backgroundJobFocusId.value;
  navOpen.value = false;
}

function openFilesPage() {
  activeView.value = 'files';
  navOpen.value = false;
}

function openSkillsPage() {
  activeView.value = 'skills';
  navOpen.value = false;
}

function openTaskSearch() {
  navOpen.value = false;
  taskSearchOpen.value = true;
}

const canSend = computed(
  () => (input.value.trim().length > 0 || pending.value.length > 0) && !loading.value,
);

function isImageFile(file: File) {
  return (
    file.type.startsWith('image/') ||
    /\.(?:jpe?g|png|webp|gif|bmp)$/i.test(file.name)
  );
}

async function onPickFile(file: File) {
  // 延长物流 + 图片 → 走磅单识别（对话内出识别卡）；其余走文本抽取附件
  if (project.value === 'yanchang' && isImageFile(file)) {
    recognizeWeighbill(file);
    return false;
  }
  try {
    const fd = new FormData();
    fd.append('file', file);
    const r = await authedFetch('/v1/upload', { method: 'POST', body: fd });
    const d = await r.json();
    if (r.ok) {
      pending.value.push({ name: d.name, text: d.text, chars: d.chars });
      if (d.truncated) message.warning(`${d.name} 内容过长，已截断`);
    } else {
      message.error(d.detail || '上传失败');
    }
  } catch {
    message.error('上传失败，请重试');
  }
  return false; // 阻止 a-upload 自动上传
}

// 磅单识别：贴图 → /recognize → 对话里推一张识别卡（可改 → 确认入库）
async function recognizeWeighbill(file: File) {
  const msg = reactive<ChatMsg>({
    id: uid(),
    role: 'assistant',
    content: '',
    tools: [],
    sources: [],
    kind: 'weighbill',
    draft: { _recognizing: true, name: file.name },
    ts: nowIso(),
  });
  messages.value.push(msg);
  await scrollBottom();
  try {
    const fd = new FormData();
    fd.append('file', file);
    const r = await authedFetch('/v1/yanchang/weighbill/recognize', { method: 'POST', body: fd });
    const d = await r.json();
    msg.draft = r.ok
      ? {
          draft_id: d.draft_id,
          recognized: d.recognized,
          issues: d.issues || [],
          status: d.status,
          _confirming: false,
        }
      : { _error: d.detail || '识别失败' };
  } catch {
    msg.draft = { _error: '识别失败，请重试' };
  }
  await scrollBottom();
}

async function confirmWeighbill(msg: ChatMsg, edits: Record<string, any>) {
  if (!msg.draft?.draft_id) return;
  msg.draft._confirming = true;
  try {
    const r = await authedFetch('/v1/yanchang/weighbill/confirm', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ draft_id: msg.draft.draft_id, edits }),
    });
    const d = await r.json();
    if (!r.ok) {
      message.error(d.detail || '入库失败');
      return;
    }
    msg.draft = {
      ...msg.draft,
      recognized: { ...msg.draft.recognized, ...edits },
      status: 'confirmed',
      weighbill_id: d.weighbill_id,
    };
    message.success(`已入库 #${d.weighbill_id}`);
  } catch {
    message.error('入库失败，请重试');
  } finally {
    if (msg.draft) msg.draft._confirming = false;
  }
}

async function resolvePlanApproval(msg: ChatMsg, decision: 'approve' | 'reject') {
  if (!msg.plan?.approval_id) return;
  msg.plan._resolving = true;
  try {
    const r = await authedFetch(`/v1/approvals/${msg.plan.approval_id}/resolve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ decision }),
    });
    const d = await r.json();
    if (!r.ok) {
      message.error(d.detail || '审批处理失败');
      return;
    }
    const next = d.result || d.preview || {};
    msg.plan = {
      ...msg.plan,
      ...next,
      approval_status: d.status,
      _resolving: false,
    };
    message.success(decision === 'approve' ? '计划已下达' : '已拒绝');
  } catch {
    message.error('审批处理失败，请重试');
  } finally {
    if (msg.plan) msg.plan._resolving = false;
  }
}

async function copyText(text: string, silent = false) {
  if (!text.trim()) {
    if (!silent) message.warning('没有可复制的内容');
    return;
  }
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
    } else {
      throw new Error('Clipboard API unavailable');
    }
  } catch {
    const textarea = document.createElement('textarea');
    textarea.value = text;
    textarea.setAttribute('readonly', 'true');
    textarea.style.position = 'fixed';
    textarea.style.left = '-9999px';
    textarea.style.top = '0';
    document.body.append(textarea);
    textarea.select();
    const ok = document.execCommand('copy');
    textarea.remove();
    if (!ok) throw new Error('execCommand copy failed');
  }
  if (!silent) message.success('已复制');
}

async function copyMsg(m: ChatMsg) {
  try {
    await copyText(m.content || '');
  } catch (error) {
    console.error(error);
    message.error('复制失败');
  }
}

// 划词引用：选中某条消息里的文字 → 浮出"引用"按钮，点击把该段作为引用带入输入框
function onSelect() {
  const sel = window.getSelection();
  const text = sel?.toString().trim() || '';
  const node = sel && sel.rangeCount ? sel.anchorNode : null;
  const el = node
    ? (node.nodeType === 3
      ? node.parentElement
      : (node as HTMLElement))
    : null;
  if (!text || !el?.closest?.('.sa-msg')) {
    quote.visible = false;
    return;
  }
  const r = sel!.getRangeAt(0).getBoundingClientRect();
  quote.text = text;
  quote.x = r.left + r.width / 2;
  quote.y = r.top - 6;
  quote.visible = true;
}
function useQuote() {
  input.value = `${input.value ? `${input.value}\n` : ''}> ${quote.text}\n\n`;
  quote.visible = false;
  nextTick(() => composerRef.value?.focus?.());
}

// 全局快捷键：Ctrl/Cmd+Shift+O 新对话、Ctrl/Cmd+K 搜索任务、Esc 停止生成
function onGlobalKey(e: KeyboardEvent) {
  const mod = e.ctrlKey || e.metaKey;
  if (mod && e.shiftKey && (e.key === 'o' || e.key === 'O')) {
    e.preventDefault();
    newChat();
    nextTick(() => composerRef.value?.focus?.());
  } else if (mod && (e.key === 'k' || e.key === 'K')) {
    e.preventDefault();
    openTaskSearch();
  } else if (e.key === 'Escape' && loading.value) {
    stop();
  }
}

async function scrollBottom() {
  await nextTick();
  const el = listEl();
  if (el) el.scrollTop = el.scrollHeight;
}

function autoScroll() {
  // 仅当用户已贴近底部才自动滚，避免上滑回看被流式 token 反复拽回底部
  const el = listEl();
  if (el && el.scrollHeight - el.scrollTop - el.clientHeight < 80) {
    // 流式期强制即时滚：容器 scroll-behavior:smooth 会让逐 token 的滚动堆成拖尾动画卡顿
    el.scrollTo({ top: el.scrollHeight, behavior: 'instant' as ScrollBehavior });
  }
}

function controlConsoleUrl(view: ControlView = 'overview', runId?: string) {
  const params = new URLSearchParams({ project: project.value });
  if (profileKey.value) params.set('profile_key', profileKey.value);
  if (view === 'runs' && threadId.value) params.set('conversationId', threadId.value);
  if (view === 'runs' && runId) {
    // 深链到该 run 的 trace 抽屉（控制台 restoreRunDrawerFromRoute 读 drawer/id/tab）
    params.set('drawer', 'run');
    params.set('id', runId);
    params.set('tab', 'event');
  }
  return `${controlViewPath(agentControlPath, view)}?${params.toString()}`;
}

function openControlConsole(view?: ControlView, runId?: string) {
  // 脱壳后本页是全屏 Agent Tab，控制台在管理壳内：新开 Tab，不整页替换当前会话。
  // 经 router.resolve 生成 href —— 生产是 hash 路由，裸路径 window.open 打不开
  globalThis.open(
    router.resolve(controlConsoleUrl(view, runId)).href,
    '_blank',
  );
}

async function downloadArtifact(artifact: FileArtifact) {
  try {
    const result = await downloadArtifactBlob({
      artifact,
      fetcher: authedFetch,
      profileKey: profileKey.value,
      project: project.value,
    });
    if (!result.ok) {
      if (result.detail === 'missing_download_url') message.warning('该文件暂未提供下载链接');
      else message.error(`下载失败：${result.detail || `HTTP ${result.status}`}`);
      return;
    }
  } catch (error) {
    console.error(error);
    message.error('下载失败');
  }
}

function previewAgentFile(file: AgentFileRef) {
  taskPanelOpen.value = true;
  selectedFile.value = file;
}

function previewArtifact(artifact: FileArtifact) {
  previewAgentFile(artifactToAgentFile(artifact));
}

function toggleTaskPanel() {
  if (selectedFile.value) {
    selectedFile.value = null;
    taskPanelOpen.value = false;
    return;
  }
  taskPanelOpen.value = !taskPanelOpen.value;
}

async function downloadAgentFile(file: AgentFileRef) {
  if (!file.downloadable) {
    message.warning('该文件暂未提供下载链接');
    return;
  }
  if (file.source === 'artifact' && file.artifact) {
    await downloadArtifact(file.artifact);
    return;
  }
  const downloadUrl = file.downloadUrl || (file.source === 'file_center' && file.assetId
    ? `/v1/files/${encodeURIComponent(file.assetId)}/download`
    : '');
  if (!downloadUrl) {
    message.warning('该文件暂未提供下载链接');
    return;
  }
  await downloadArtifact({
    download_url: downloadUrl,
    downloadUrl,
    kind: file.ext?.replace(/^\./, ''),
    mime_type: file.mimeType,
    name: file.name,
    path: file.displayPath,
    size: file.size,
  });
}

function newChat() {
  messages.value = [];
  threadId.value = undefined;
  selectedFile.value = null;
  taskPanelOpen.value = false;
  editingIndex.value = -1; // 会话切换必须清编辑态，否则新会话同下标消息会渲染成编辑框
  navOpen.value = false;
}

async function send() {
  const text = input.value.trim();
  if ((!text && pending.value.length === 0) || loading.value) return;
  input.value = '';
  const atts = [...pending.value];
  pending.value = [];
  // 发给后端的消息=问题+附件正文（持久化、agent 可见、追问有上下文）；显示只问题+chip
  const wire = text + atts.map((a) => `\n\n【附件：${a.name}】\n${a.text}`).join('');
  const a = await runTurn({
    text: wire,
    displayText: text || '（见附件）',
    attachments: atts.length > 0
      ? atts.map((x) => ({ name: x.name, chars: x.chars }))
      : undefined,
  });
  if (a.error && !a.content) {
    input.value = text;
    pending.value = atts; // 失败还原输入与附件
  }
}

async function regenerate(i: number) {
  if (loading.value) return;
  const userMsg = messages.value[i - 1];
  if (!userMsg || userMsg.role !== 'user') return;
  editingIndex.value = -1; // 截断前清编辑态，避免悬空下标
  const keep = i; // 保留 [0..i-1]（含上一 user 轮），丢弃该助手消息后重答
  messages.value = messages.value.slice(0, i);
  await runTurn({ text: userMsg.content, truncateTo: keep, regenerate: true });
}

async function confirmEdit(i: number, text: string) {
  const next = text.trim();
  if (!next || loading.value) return;
  editingIndex.value = -1;
  const keep = i; // 截断到第 i 条之前（丢弃旧 user@i 及其后），以新文本续写
  messages.value = messages.value.slice(0, i);
  await runTurn({ text: next, truncateTo: keep });
}

async function toggleFeedback(m: ChatMsg, rating: 'down' | 'up') {
  if (!threadId.value || !m.ts) return;
  const prev = m.feedback;
  const next = prev?.rating === rating ? undefined : { rating };
  m.feedback = next;
  try {
    if (next) {
      await submitFeedback(authedFetch, threadId.value, m.ts, next);
    }
  } catch {
    m.feedback = prev;
    message.error('反馈提交失败');
  }
}

function streaming(i: number) {
  return loading.value && i === messages.value.length - 1;
}

// 双保险：openConversation 直接换 threadId 不走 newChat，编辑态跟随会话重置
watch(threadId, () => {
  editingIndex.value = -1;
});

onMounted(() => {
  applyRouteFilters();
  migrateDefaultProject();
  loadConversations();
  loadProfiles();
  window.addEventListener('keydown', onGlobalKey);
});
watch(
  [
    () => route.name,
    // 全屏裸路由 /agent/:project 的项目段（同名路由间跳转时 route.name 不变，必须单独监听）
    () => route.params.project,
    () => route.query.project,
    () => route.query.profile_key,
  ],
  async () => {
    if (!applyRouteFilters()) return;
    newChat();
    await loadConversations();
    await loadProfiles();
  },
);
onUnmounted(() => window.removeEventListener('keydown', onGlobalKey));
</script>

<template>
  <!-- 脱壳全屏根：light 类把 design-tokens 的亮色变量作用域化到本页（D1 亮色锁定） -->
  <div class="sa-page light">
    <!-- getContainer=false：抽屉留在 .sa-page 子树内，吃到 light 作用域（Phase 1 审查 #4）。
         v-if 只看 isMobile：开合交给 open 驱动，销毁节点会掐掉关闭动画 -->
    <Drawer
      v-if="isMobile"
      v-model:open="navOpen"
      placement="left"
      :width="320"
      :closable="false"
      :get-container="false"
      :body-style="{ padding: '12px' }"
    >
      <ConversationSidebar
        :conversations="conversations"
        :active-id="threadId"
        :active-view="activeView"
        :project-logo="projectLogo"
        :project-title="projectHeadline"
        :project-sub="projectSub"
        :project-version="projectVersion"
        @open="openConversationFromSidebar"
        @new="startNewChat"
        @open-files="openFilesPage"
        @open-jobs="openBackgroundJobs"
        @open-skills="openSkillsPage"
        @open-tasks="openTasksPage"
        @open-task-search="openTaskSearch"
        @toggle-sidebar="navOpen = false"
        @clear-history="clearConversationHistory"
        @delete="deleteConversation"
        @rename="renameConversation"
        @pin="pinConversation"
      />
    </Drawer>
    <div class="sa-wrap">
      <!-- a11y：键盘/读屏用户跳过头部与侧栏，直达对话内容 -->
      <a class="sa-skip" href="#sa-main">跳到对话内容</a>
      <!-- 会话侧栏：桌面内联 / 移动端抽屉，共用 ConversationSidebar -->
      <aside class="sa-side" :class="{ 'sa-side--collapsed': sidebarCollapsed }">
        <ConversationSidebar
          :conversations="conversations"
          :active-id="threadId"
          :active-view="activeView"
          :collapsed="sidebarCollapsed"
          :project-logo="projectLogo"
          :project-title="projectHeadline"
          :project-sub="projectSub"
          :project-version="projectVersion"
          @open="openConversationFromSidebar"
          @new="startNewChat"
          @open-files="openFilesPage"
          @open-jobs="openBackgroundJobs"
          @open-skills="openSkillsPage"
          @open-tasks="openTasksPage"
          @open-task-search="openTaskSearch"
          @toggle-sidebar="sidebarCollapsed = !sidebarCollapsed"
          @clear-history="clearConversationHistory"
          @delete="deleteConversation"
          @rename="renameConversation"
          @pin="pinConversation"
        />
      </aside>

      <!-- 对话主区：空会话时切 ArkClaw 构图（标题 ~26vh + 输入框紧随，见下方样式） -->
      <div v-if="activeView === 'chat'" class="sa-workbench">
        <section
          class="sa-chat"
          :class="{ 'sa-chat--empty': messages.length === 0 }"
        >
          <ChatHeader
            :is-mobile="isMobile"
            :project-logo="projectLogo"
            :project-title="projectHeadline"
            :project-sub="projectSub"
            :project-version="projectVersion"
            :last-turn-stats="lastTurnStats"
            :task-panel-open="taskPanelOpen || !!selectedFile"
            @open-nav="navOpen = true"
            @open-jobs="() => openBackgroundJobs()"
            @open-tasks="openTasksPage"
            @open-console="() => openControlConsole()"
            @toggle-task-panel="toggleTaskPanel"
          />

          <MessageThread
            ref="threadRef"
            :messages="messages"
            @mouseup="onSelect"
            @scrolled="quote.visible = false"
          >
            <template #empty>
              <WelcomeSection :headline="projectHeadline" :sub="projectSub" />
            </template>
            <template #message="{ m, i }">
              <MessageItem
                :m="m"
                :streaming="streaming(i)"
                :retryable="i === messages.length - 1 && !loading"
                :editing="editingIndex === i"
                :loading="loading"
                :is-last="i === messages.length - 1"
                @confirm-weighbill="(e) => confirmWeighbill(m, e)"
                @approve-plan="resolvePlanApproval(m, 'approve')"
                @reject-plan="resolvePlanApproval(m, 'reject')"
                @regenerate="regenerate(i)"
                @open-job="(jobId) => openBackgroundJobs(jobId)"
                @download-artifact="downloadArtifact"
                @preview-artifact="previewArtifact"
                @trace="(runId) => openControlConsole('runs', runId)"
                @feedback="(r) => toggleFeedback(m, r)"
                @copy="copyMsg(m)"
                @start-edit="editingIndex = i"
                @confirm-edit="(t) => confirmEdit(i, t)"
                @cancel-edit="editingIndex = -1"
              />
            </template>
          </MessageThread>

          <ChatComposer
            ref="composerRef"
            v-model="input"
            v-model:profile-key="profileKey"
            :loading="loading"
            :can-send="canSend"
            :project="project"
            :guide-items="guideItems"
            :pending="pending"
            :profiles="availableProfiles"
            :show-pills="messages.length === 0"
            :before-upload="onPickFile"
            @send="send"
            @stop="stop"
            @remove-pending="(idx) => pending.splice(idx, 1)"
            @suggest="useSuggestion"
          />
        </section>
        <FilePreviewPane
          v-if="selectedFile"
          :file="selectedFile"
          :fetcher="authedFetch"
          :project="project"
          :profile-key="profileKey"
          @close="selectedFile = null"
          @download="downloadAgentFile"
        />
        <AgentFileRail
          v-else-if="taskPanelOpen"
          :artifacts="artifactFiles"
          :uploads="uploadFiles"
          @download="downloadAgentFile"
          @preview="previewAgentFile"
        />
      </div>
      <TasksPage
        v-else-if="activeView === 'tasks'"
        :fetcher="authedFetch"
        :project="project"
        :profile-key="profileKey"
        @open-conversation="openTaskConversation"
      />
      <BackgroundJobsPage
        v-else-if="activeView === 'jobs'"
        :fetcher="authedFetch"
        :project="project"
        :profile-key="profileKey"
        :focus-job-id="backgroundJobFocusId"
        @close="activeView = 'chat'"
        @download-artifact="downloadArtifact"
        @open-trace="(runId) => openControlConsole('runs', runId)"
      />
      <FileCenterPage
        v-else-if="activeView === 'files'"
        :fetcher="authedFetch"
        :project="project"
        :profile-key="profileKey"
      />
      <SkillCenterPage
        v-else
        :fetcher="authedFetch"
        :project="project"
        :profile-key="profileKey"
        :project-title="projectHeadline"
        @open-skill-proposals="() => openControlConsole('skills')"
      />
      <button
        v-if="activeView === 'chat' && quote.visible"
        class="sa-quote"
        :style="{ left: `${quote.x}px`, top: `${quote.y}px` }"
        type="button"
        @mousedown.prevent
        @click="useQuote"
      >
        引用
      </button>
    </div>
    <TaskSearchModal
      v-model:open="taskSearchOpen"
      :conversations="conversations"
      :active-id="threadId"
      @open-conversation="openConversationFromSidebar"
    />
  </div>
</template>

<style scoped>
/* 脱壳全屏根容器：自撑视口高（dvh 兼容移动端地址栏收缩），内部各区自滚动。
   position:relative 给 getContainer=false 的抽屉当定位上下文 */
.sa-page {
  position: relative;
  height: 100vh; /* 不识别 dvh 的老内核（现场安卓 WebView/X5）回退 */
  height: 100dvh;
  overflow: hidden;
  background: hsl(var(--background));
}
.sa-wrap {
  display: flex;
  height: 100%;
  min-height: 0;
}
/* 侧栏容器（内容在 ConversationSidebar 组件内）：比主区深一档、无边框线（对标 ArkClaw） */
.sa-side {
  flex: 0 0 320px;
  min-width: 0; /* 关键：否则长标题的 min-content 会 override flex-basis，把侧栏撑到半屏宽 */
  min-height: 0;
  padding: 18px 12px 14px;
  overflow: hidden;
  background: hsl(var(--background));
  border-right: 1px solid hsl(var(--border));
  transition: flex-basis 0.18s ease;
}
.sa-side--collapsed {
  flex-basis: 72px;
  padding-inline: 10px;
}
.sa-workbench {
  display: flex;
  flex: 1;
  min-width: 0;
  min-height: 0;
}
/* 对话主区 */
.sa-chat {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  padding: 12px 16px 16px;
}
/* 空会话构图（对标 ArkClaw）：欢迎标题距顶约 1/4 视口，输入卡片紧随其下，不再钉在底部。
   flex-shrink 保留 1：矮视口下欢迎区可压缩（内部自滚），composer 永远可见 */
.sa-chat--empty .sa-thread {
  flex: 0 1 auto;
}
.sa-chat--empty :deep(.sa-chat__empty) {
  min-height: 0;
  padding: 16vh 24px 82px;
}
@media (max-width: 640px) {
  .sa-chat--empty :deep(.sa-chat__empty) {
    padding: 12vh 8px 24px;
  }
}
/* a11y：跳过链接——默认藏在视口上方，键盘聚焦时滑入 */
.sa-skip {
  position: fixed;
  top: -48px;
  left: 12px;
  z-index: 100;
  padding: 7px 14px;
  font-size: 13px;
  color: #fff;
  background: hsl(var(--primary));
  border-radius: 0 0 8px 8px;
  transition: top 0.16s ease;
}
.sa-skip:focus {
  top: 0;
}
/* a11y：键盘聚焦可见轮廓（仅键盘 Tab，鼠标点击不显示）；:deep 穿透子组件，作用域限 sa-wrap 不外泄 */
.sa-wrap :deep(:focus-visible) {
  outline: 2px solid hsl(var(--primary));
  outline-offset: 2px;
  border-radius: 5px;
}
.sa-quote {
  position: fixed;
  z-index: 50;
  padding: 3px 10px;
  font-size: 12px;
  color: #fff;
  cursor: pointer;
  background: hsl(var(--primary));
  border: none;
  border-radius: 6px;
  box-shadow: 0 2px 8px hsl(0 0% 0% / 0.25);
  transform: translate(-50%, -100%);
}
/* 响应式：中屏收窄桌面侧栏；窄屏(<640)由 isMobile 切换为抽屉（见模板），不再 display:none 死角 */
@media (max-width: 900px) {
  .sa-side {
    flex-basis: 288px;
  }
  .sa-side--collapsed {
    flex-basis: 72px;
  }
}
@media (max-width: 640px) {
  .sa-side {
    display: none;
  }
  .sa-workbench {
    min-width: 0;
  }
  .sa-chat {
    padding: 10px 10px 12px;
  }
}
</style>
