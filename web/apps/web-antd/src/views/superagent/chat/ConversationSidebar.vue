<script setup lang="ts">
import type { Conversation } from './types';

import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue';

import { IconifyIcon } from '@vben/icons';
import { preferences } from '@vben/preferences';
import { useUserStore } from '@vben/stores';

import { message, Modal } from 'ant-design-vue';

import { getUserProfile } from '#/api/system/user/profile';
import { useAuthStore } from '#/store';

const props = withDefaults(
  defineProps<{
    activeId?: string;
    collapsed?: boolean;
    conversations: Conversation[];
    activeView?: 'chat' | 'files' | 'jobs' | 'skills' | 'tasks';
    projectLogo?: string;
    projectSub?: string;
    projectTitle?: string;
    projectVersion?: string;
  }>(),
  {
    activeView: 'chat',
    collapsed: false,
    projectLogo: '',
    projectSub: '',
    projectTitle: '通用伙伴',
    projectVersion: '',
  },
);

const emit = defineEmits<{
  clearHistory: [c: Conversation];
  delete: [c: Conversation];
  new: [];
  open: [c: Conversation];
  openFiles: [];
  openJobs: [];
  openSkills: [];
  openTaskSearch: [];
  openTasks: [];
  pin: [c: Conversation, pinned: boolean];
  rename: [c: Conversation, title: string];
  toggleSidebar: [];
}>();

const userStore = useUserStore();
const authStore = useAuthStore();
const profileMenuOpen = ref(false);
const profileDeptName = ref('');
const renameDraft = ref('');
const renamingTaskId = ref<string>();
const taskMenuOpenId = ref<string>();
const taskMenuPosition = ref<{ left: number; top: number }>();

interface NavItem {
  action?: 'files' | 'jobs' | 'new' | 'skills' | 'tasks';
  icon: string;
  key: string;
  label: string;
}

const navItems: NavItem[] = [
  { action: 'new', icon: 'lucide:square-pen', key: 'launch', label: '发起任务' },
  { action: 'tasks', icon: 'lucide:alarm-clock', key: 'tasks', label: '定时任务' },
  { action: 'jobs', icon: 'lucide:activity', key: 'jobs', label: '后台任务' },
  { action: 'files', icon: 'lucide:folder', key: 'files', label: '文件管理' },
  { action: 'skills', icon: 'lucide:wrench', key: 'skills', label: '技能中心' },
];

const activeNavKey = computed(() => {
  if (props.activeView === 'tasks') return 'tasks';
  if (props.activeView === 'jobs') return 'jobs';
  if (props.activeView === 'files') return 'files';
  if (props.activeView === 'skills') return 'skills';
  return 'launch';
});

const projectSubLabel = computed(() =>
  [props.projectSub, props.projectVersion].filter(Boolean).join(' '),
);
const projectLabel = computed(() =>
  projectSubLabel.value
    ? `${props.projectTitle} · ${projectSubLabel.value}`
    : props.projectTitle,
);
const pinyinCollator = new Intl.Collator('zh-Hans-u-co-pinyin');
const pinyinInitialBoundaries = [
  ['A', '\u963f'],
  ['B', '\u516b'],
  ['C', '\u568c'],
  ['D', '\u642d'],
  ['E', '\u86fe'],
  ['F', '\u53d1'],
  ['G', '\u5676'],
  ['H', '\u54c8'],
  ['J', '\u51fb'],
  ['K', '\u5580'],
  ['L', '\u5783'],
  ['M', '\u5988'],
  ['N', '\u62ff'],
  ['O', '\u54e6'],
  ['P', '\u556a'],
  ['Q', '\u671f'],
  ['R', '\u7136'],
  ['S', '\u6492'],
  ['T', '\u584c'],
  ['W', '\u6316'],
  ['X', '\u6614'],
  ['Y', '\u538b'],
  ['Z', '\u531d'],
] as const;
const projectAvatar = computed(() => nameInitial(props.projectTitle));

const userInfo = computed(() => userStore.userInfo);
const userName = computed(
  () =>
    userInfo.value?.nickname ||
    userInfo.value?.username ||
    userInfo.value?.realName ||
    '当前用户',
);
const userOrg = computed(
  () => profileDeptName.value || getDeptName(userInfo.value),
);
const userAvatar = computed(
  () => userInfo.value?.avatar || preferences.app.defaultAvatar,
);
const userInitial = computed(() => userName.value.slice(0, 1).toUpperCase());

const taskItems = computed(() => props.conversations.slice(0, 8));
const activeTaskMenuItem = computed(() =>
  taskItems.value.find((item) => item.id === taskMenuOpenId.value),
);

onMounted(async () => {
  window.addEventListener('click', closeTaskMenu);
  window.addEventListener('resize', closeTaskMenu);
  window.addEventListener('scroll', closeTaskMenu, true);
  try {
    const profile = await getUserProfile();
    profileDeptName.value = getDeptName(profile);
  } catch {
    profileDeptName.value = '';
  }
});

onBeforeUnmount(() => {
  window.removeEventListener('click', closeTaskMenu);
  window.removeEventListener('resize', closeTaskMenu);
  window.removeEventListener('scroll', closeTaskMenu, true);
});

function closeTaskMenu() {
  taskMenuOpenId.value = undefined;
  taskMenuPosition.value = undefined;
}

function getDeptName(source?: any) {
  const dept = source?.dept;
  const name =
    (typeof dept?.name === 'string' && dept.name) ||
    (typeof dept?.label === 'string' && dept.label) ||
    (typeof source?.deptName === 'string' && source.deptName) ||
    (typeof source?.departmentName === 'string' && source.departmentName) ||
    '';
  return name.trim();
}

function nameInitial(value: string) {
  const first = Array.from(value.trim())[0] || '';
  if (/^[A-Za-z]$/.test(first)) return first.toUpperCase();
  if (!isCjk(first)) return 'V';
  for (let i = pinyinInitialBoundaries.length - 1; i >= 0; i -= 1) {
    const [letter, boundary] = pinyinInitialBoundaries[i]!;
    if (pinyinCollator.compare(first, boundary) >= 0) return letter;
  }
  return 'V';
}

function isCjk(value: string) {
  const code = value.codePointAt(0) || 0;
  return (
    (code >= 0x3400 && code <= 0x9fff) ||
    (code >= 0xf900 && code <= 0xfaff) ||
    (code >= 0x20_000 && code <= 0x2f_fff)
  );
}

function onNavClick(item: NavItem) {
  if (item.action === 'new') {
    emit('new');
    return;
  }
  if (item.action === 'tasks') {
    emit('openTasks');
    return;
  }
  if (item.action === 'jobs') {
    emit('openJobs');
    return;
  }
  if (item.action === 'files') {
    emit('openFiles');
    return;
  }
  if (item.action === 'skills') {
    emit('openSkills');
    return;
  }
  message.info(`${item.label}入口建设中`);
}

function openTask(c: Conversation) {
  if (renamingTaskId.value === c.id) return;
  closeTaskMenu();
  emit('open', c);
}

function toggleTaskMenu(c: Conversation, event: MouseEvent) {
  renamingTaskId.value = undefined;
  if (taskMenuOpenId.value === c.id) {
    closeTaskMenu();
    return;
  }
  taskMenuOpenId.value = c.id;
  positionTaskMenu(event.currentTarget);
}

function positionTaskMenu(target: EventTarget | null) {
  if (!(target instanceof HTMLElement)) {
    taskMenuPosition.value = undefined;
    return;
  }
  const rect = target.getBoundingClientRect();
  const menuWidth = 156;
  const menuHeight = 122;
  const gutter = 8;
  const left = Math.min(
    window.innerWidth - menuWidth - gutter,
    Math.max(gutter, rect.right - menuWidth),
  );
  const belowTop = rect.bottom + 6;
  const top =
    belowTop + menuHeight > window.innerHeight - gutter
      ? Math.max(gutter, rect.top - menuHeight - 6)
      : belowTop;
  taskMenuPosition.value = { left, top };
}

function startRename(c: Conversation) {
  taskMenuOpenId.value = undefined;
  renamingTaskId.value = c.id;
  renameDraft.value = c.title || '新任务';
  void nextTick(() => {
    const input = document.querySelector<HTMLInputElement>('.sa-side__task-rename');
    input?.focus();
    input?.select();
  });
}

function cancelRename() {
  renamingTaskId.value = undefined;
  renameDraft.value = '';
}

function commitRename(c: Conversation) {
  if (renamingTaskId.value !== c.id) return;
  const title = renameDraft.value.trim();
  cancelRename();
  if (!title) {
    message.warning('任务名称不能为空');
    return;
  }
  if (title !== c.title) emit('rename', c, title);
}

function confirmClearHistory(c: Conversation) {
  taskMenuOpenId.value = undefined;
  Modal.confirm({
    title: '清除历史记录',
    content: `将清空“${c.title || '新任务'}”中的对话消息，任务仍会保留。`,
    okText: '清除',
    okType: 'danger',
    cancelText: '取消',
    onOk: () => emit('clearHistory', c),
  });
}

function confirmDeleteTask(c: Conversation) {
  taskMenuOpenId.value = undefined;
  Modal.confirm({
    title: '删除任务',
    content: `将删除“${c.title || '新任务'}”及其历史记录，此操作不可恢复。`,
    okText: '删除',
    okType: 'danger',
    cancelText: '取消',
    onOk: () => emit('delete', c),
  });
}

function showHelp() {
  profileMenuOpen.value = false;
  message.info('帮助中心建设中');
}

async function logout() {
  profileMenuOpen.value = false;
  await authStore.logout();
}
</script>

<template>
  <div
    class="sa-side__inner"
    :class="{ 'sa-side__inner--collapsed': collapsed }"
  >
    <div class="sa-side__brand">
      <div v-if="!collapsed" class="sa-side__brand-text">
        <span class="sa-side__brand-name">VangoAgent</span>
        <span class="sa-side__brand-edition">企业版</span>
      </div>
      <button
        type="button"
        class="sa-side__collapse"
        :aria-label="collapsed ? '展开侧边栏' : '收起侧边栏'"
        :title="collapsed ? '展开侧边栏' : '收起侧边栏'"
        @click="emit('toggleSidebar')"
      >
        <IconifyIcon
          :icon="collapsed ? 'lucide:panel-left-open' : 'lucide:panel-left-close'"
        />
      </button>
    </div>

    <button
      v-if="!collapsed"
      type="button"
      class="sa-side__project"
      :aria-label="projectLabel"
      :title="projectLabel"
    >
      <span v-if="projectLogo" class="sa-side__project-logo">
        <img :src="projectLogo" :alt="projectTitle" />
      </span>
      <span v-else class="sa-side__project-avatar">{{ projectAvatar }}</span>
      <span
        class="sa-side__project-copy"
        :class="{ 'sa-side__project-copy--logo': projectLogo }"
      >
        <span class="sa-side__project-title">{{ projectTitle }}</span>
        <span v-if="projectSubLabel" class="sa-side__project-sub">{{ projectSubLabel }}</span>
      </span>
    </button>

    <nav class="sa-side__nav" aria-label="主要功能导航">
      <button
        v-for="item in navItems"
        :key="item.key"
        type="button"
        class="sa-side__nav-item"
        :class="{ 'sa-side__nav-item--active': item.key === activeNavKey }"
        :title="collapsed ? item.label : undefined"
        @click="onNavClick(item)"
      >
        <IconifyIcon :icon="item.icon" class="sa-side__nav-icon" />
        <span v-if="!collapsed" class="sa-side__nav-label">{{ item.label }}</span>
      </button>
    </nav>

    <section v-if="!collapsed" class="sa-side__tasks" aria-label="我的任务">
      <div class="sa-side__tasks-head">
        <span>我的任务</span>
        <button
          type="button"
          class="sa-side__shortcut"
          aria-label="搜索任务"
          @click="emit('openTaskSearch')"
        >
          <IconifyIcon icon="lucide:search" />
          <span>Ctrl+K</span>
        </button>
      </div>
      <div class="sa-side__task-list">
        <div
          v-for="(c, index) in taskItems"
          :key="c.id"
          class="sa-side__task-wrap"
          :class="{
            'sa-side__task-wrap--active': c.id === activeId,
            'sa-side__task-wrap--menu-open': taskMenuOpenId === c.id,
          }"
        >
          <button
            v-if="renamingTaskId !== c.id"
            type="button"
            class="sa-side__task"
            @click="openTask(c)"
          >
            <IconifyIcon
              :icon="
                c.id === activeId
                  ? 'lucide:loader-circle'
                  : index === 0
                    ? 'lucide:circle'
                    : 'lucide:message-circle'
              "
              class="sa-side__task-icon"
            />
            <span class="sa-side__task-title">{{ c.title || '新任务' }}</span>
          </button>
          <div v-else class="sa-side__task sa-side__task--editing">
            <IconifyIcon
              :icon="c.id === activeId ? 'lucide:loader-circle' : 'lucide:message-circle'"
              class="sa-side__task-icon"
            />
            <input
              v-model="renameDraft"
              class="sa-side__task-rename"
              maxlength="40"
              aria-label="任务名称"
              @blur="commitRename(c)"
              @click.stop
              @keydown.enter.prevent.stop="commitRename(c)"
              @keydown.escape.prevent.stop="cancelRename"
            />
          </div>
          <button
            type="button"
            class="sa-side__task-menu-trigger"
            aria-label="任务菜单"
            :aria-expanded="taskMenuOpenId === c.id"
            :aria-controls="`sa-task-menu-${c.id}`"
            @click.stop="toggleTaskMenu(c, $event)"
            @keydown.escape.stop="closeTaskMenu"
          >
            <IconifyIcon icon="lucide:ellipsis" />
          </button>
        </div>
        <div v-if="taskItems.length === 0" class="sa-side__empty">
          暂无任务
        </div>
      </div>
    </section>

    <div class="sa-side__spacer"></div>

    <div class="sa-side__profile">
      <div class="sa-side__profile-wrap">
        <button
          type="button"
          class="sa-side__profile-main"
          :title="collapsed ? userName : undefined"
          @click="profileMenuOpen = !profileMenuOpen"
          @keydown.escape="profileMenuOpen = false"
        >
          <span class="sa-side__avatar">
            <img v-if="userAvatar" :src="userAvatar" alt="" />
            <span v-else>{{ userInitial }}</span>
          </span>
          <span v-if="!collapsed" class="sa-side__profile-text">
            <span class="sa-side__profile-name">{{ userName }}</span>
            <span v-if="userOrg" class="sa-side__profile-org">{{ userOrg }}</span>
          </span>
        </button>
        <div
          v-if="profileMenuOpen && !collapsed"
          class="sa-side__profile-menu"
          role="menu"
        >
          <button type="button" role="menuitem" @click="showHelp">
            <IconifyIcon icon="lucide:circle-help" />
            帮助
          </button>
          <button type="button" role="menuitem" @click="logout">
            <IconifyIcon icon="lucide:log-out" />
            退出登录
          </button>
        </div>
      </div>
      <div v-if="!collapsed" class="sa-side__profile-actions" aria-hidden="true">
        <button type="button" title="消息">
          <IconifyIcon icon="lucide:mail" />
        </button>
        <button type="button" title="数据">
          <IconifyIcon icon="lucide:bar-chart-3" />
        </button>
        <button type="button" title="通知">
          <IconifyIcon icon="lucide:bell" />
        </button>
      </div>
    </div>

    <Teleport to="body">
      <div
        v-if="activeTaskMenuItem && taskMenuPosition"
        :id="`sa-task-menu-${activeTaskMenuItem.id}`"
        class="sa-side__task-menu sa-side__task-menu--floating"
        :style="{
          left: `${taskMenuPosition.left}px`,
          top: `${taskMenuPosition.top}px`,
        }"
        role="menu"
        @click.stop
        @keydown.escape.stop="closeTaskMenu"
      >
        <button type="button" role="menuitem" @click="startRename(activeTaskMenuItem)">
          重命名
        </button>
        <button
          type="button"
          role="menuitem"
          class="sa-side__task-menu-danger"
          @click="confirmClearHistory(activeTaskMenuItem)"
        >
          清除历史记录
        </button>
        <button
          type="button"
          role="menuitem"
          class="sa-side__task-menu-danger"
          @click="confirmDeleteTask(activeTaskMenuItem)"
        >
          删除
        </button>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.sa-side__inner {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  color: hsl(var(--foreground));
}

.sa-side__brand {
  display: flex;
  align-items: center;
  height: 52px;
  padding-left: 4px;
  margin-bottom: 24px;
}

.sa-side__brand-text {
  display: flex;
  min-width: 0;
  align-items: baseline;
  gap: 5px;
}

.sa-side__brand-name {
  font-size: 21px;
  font-weight: 700;
  line-height: 1;
  letter-spacing: 0;
}

.sa-side__brand-edition {
  flex: 0 0 auto;
  font-size: 12px;
  font-weight: 700;
  line-height: 1;
  color: hsl(var(--foreground));
  transform: skew(-8deg);
  transform-origin: left center;
}

.sa-side__collapse {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  margin-left: auto;
  font-size: 18px;
  color: hsl(var(--foreground) / 0.82);
  cursor: pointer;
  background: transparent;
  border: none;
  border-radius: 9px;
}

.sa-side__collapse:hover {
  background: hsl(var(--foreground) / 0.06);
}

.sa-side__project {
  display: flex;
  align-items: center;
  width: 100%;
  height: 58px;
  gap: 10px;
  padding: 0 12px;
  margin-bottom: 16px;
  overflow: hidden;
  color: hsl(var(--foreground));
  cursor: default;
  background: hsl(var(--background));
  border: 1px solid hsl(232 100% 87% / 0.72);
  border-radius: 13px;
}

.sa-side__project-logo {
  display: flex;
  flex: 0 1 168px;
  align-items: center;
  justify-content: flex-start;
  height: 40px;
  min-width: 0;
  overflow: hidden;
}

.sa-side__project-logo img {
  display: block;
  max-width: 100%;
  max-height: 100%;
  object-fit: contain;
}

.sa-side__project-avatar {
  display: grid;
  flex: 0 0 auto;
  width: 32px;
  height: 32px;
  place-items: center;
  font-size: 16px;
  color: hsl(220 80% 34%);
  background: hsl(218 100% 96%);
  border: 1px solid hsl(221 95% 84%);
  border-radius: 50%;
}

.sa-side__project-copy {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
  align-items: flex-start;
  justify-content: center;
  line-height: 1.2;
}

.sa-side__project-copy--logo {
  flex: 0 1 auto;
  align-items: flex-start;
}

.sa-side__project-title {
  max-width: 100%;
  min-width: 0;
  overflow: hidden;
  font-size: 15px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sa-side__project-sub {
  max-width: 100%;
  margin-top: 3px;
  overflow: hidden;
  font-size: 12px;
  color: var(--sa-text-2, hsl(var(--muted-foreground)));
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sa-side__project-copy--logo .sa-side__project-sub {
  margin-top: 3px;
  font-size: 13px;
  font-weight: 500;
}

.sa-side__nav {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-bottom: 34px;
}

.sa-side__nav-item {
  display: flex;
  align-items: center;
  width: 100%;
  height: 48px;
  gap: 15px;
  padding: 0 16px;
  font-size: 18px;
  color: hsl(var(--foreground));
  cursor: pointer;
  background: transparent;
  border: none;
  border-radius: 12px;
}

.sa-side__nav-item:hover {
  background: hsl(var(--foreground) / 0.045);
}

.sa-side__nav-item--active {
  background: hsl(250 14% 88%);
}

.sa-side__nav-icon {
  flex: 0 0 auto;
  width: 22px;
  height: 22px;
}

.sa-side__nav-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sa-side__tasks {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-height: 0;
  margin-bottom: 10px;
  overflow: hidden;
}

.sa-side__tasks-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 14px 12px 14px;
  font-size: 16px;
  color: var(--sa-text-2, hsl(var(--muted-foreground)));
}

.sa-side__shortcut {
  display: inline-flex;
  align-items: center;
  min-height: 32px;
  gap: 8px;
  padding: 0 4px;
  font-size: 16px;
  color: var(--sa-text-2, hsl(var(--muted-foreground)));
  cursor: pointer;
  background: transparent;
  border: none;
}

.sa-side__shortcut:hover {
  color: hsl(var(--foreground));
}

.sa-side__task-list {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 2px;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding-bottom: 4px;
}

.sa-side__task-wrap {
  position: relative;
  border-radius: 10px;
}

.sa-side__task {
  display: flex;
  align-items: center;
  width: 100%;
  height: 40px;
  gap: 14px;
  padding: 0 46px 0 14px;
  overflow: hidden;
  font-size: 16px;
  color: hsl(var(--foreground));
  cursor: pointer;
  background: transparent;
  border: none;
  border-radius: 10px;
}

.sa-side__task-wrap:hover,
.sa-side__task-wrap--active {
  background: hsl(var(--foreground) / 0.045);
}

.sa-side__task--editing {
  cursor: default;
}

.sa-side__task-icon {
  flex: 0 0 auto;
  width: 18px;
  height: 18px;
  color: hsl(var(--foreground) / 0.34);
}

.sa-side__task-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-align: left;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sa-side__task-rename {
  flex: 1;
  min-width: 0;
  height: 28px;
  padding: 0 8px;
  font-size: 15px;
  color: hsl(var(--foreground));
  background: hsl(var(--background));
  border: 1px solid hsl(var(--border));
  border-radius: 7px;
  outline: none;
}

.sa-side__task-rename:focus {
  border-color: hsl(222 74% 58%);
  box-shadow: 0 0 0 2px hsl(222 74% 58% / 0.16);
}

.sa-side__task-menu-trigger {
  position: absolute;
  top: 50%;
  right: 8px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  font-size: 18px;
  color: var(--sa-text-2, hsl(var(--muted-foreground)));
  cursor: pointer;
  pointer-events: none;
  background: transparent;
  border: none;
  border-radius: 8px;
  opacity: 0;
  transform: translateY(-50%);
}

.sa-side__task-wrap:hover .sa-side__task-menu-trigger,
.sa-side__task-wrap:focus-within .sa-side__task-menu-trigger,
.sa-side__task-wrap--active .sa-side__task-menu-trigger,
.sa-side__task-wrap--menu-open .sa-side__task-menu-trigger {
  pointer-events: auto;
  opacity: 1;
}

.sa-side__task-menu-trigger:hover {
  color: hsl(var(--foreground));
  background: hsl(var(--foreground) / 0.07);
}

.sa-side__task-menu {
  position: absolute;
  top: 36px;
  right: 6px;
  z-index: 30;
  width: 156px;
  padding: 6px;
  background: hsl(var(--background));
  border: 1px solid hsl(var(--border));
  border-radius: 8px;
  box-shadow: 0 16px 34px hsl(0 0% 0% / 0.14);
}

.sa-side__task-menu--floating {
  position: fixed;
  right: auto;
  z-index: 3000;
}

.sa-side__task-menu button {
  display: flex;
  align-items: center;
  width: 100%;
  height: 36px;
  padding: 0 10px;
  font-size: 15px;
  color: hsl(var(--foreground));
  text-align: left;
  cursor: pointer;
  background: transparent;
  border: none;
  border-radius: 6px;
}

.sa-side__task-menu button:hover {
  background: hsl(var(--foreground) / 0.06);
}

.sa-side__task-menu button.sa-side__task-menu-danger {
  color: hsl(0 84% 58%);
}

.sa-side__empty {
  padding: 14px;
  font-size: 13px;
  color: hsl(var(--foreground) / 0.42);
}

.sa-side__spacer {
  flex: 0 0 12px;
  min-height: 12px;
}

.sa-side__profile {
  position: relative;
  display: flex;
  align-items: center;
  gap: 10px;
  padding-top: 12px;
}

.sa-side__profile-wrap {
  position: relative;
  min-width: 0;
}

.sa-side__profile-main {
  display: flex;
  align-items: center;
  min-width: 0;
  gap: 10px;
  padding: 4px;
  color: hsl(var(--foreground));
  cursor: pointer;
  background: transparent;
  border: none;
  border-radius: 12px;
}

.sa-side__profile-main:hover {
  background: hsl(var(--foreground) / 0.045);
}

.sa-side__avatar {
  display: grid;
  flex: 0 0 auto;
  width: 34px;
  height: 34px;
  overflow: hidden;
  place-items: center;
  font-size: 13px;
  font-weight: 700;
  color: #fff;
  background: hsl(357 72% 53%);
  border-radius: 50%;
}

.sa-side__avatar img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.sa-side__profile-text {
  display: flex;
  min-width: 76px;
  flex-direction: column;
  align-items: flex-start;
  line-height: 1.15;
}

.sa-side__profile-name,
.sa-side__profile-org {
  max-width: 112px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sa-side__profile-name {
  font-size: 15px;
  font-weight: 500;
}

.sa-side__profile-org {
  margin-top: 3px;
  font-size: 11px;
  color: var(--sa-text-3, hsl(var(--muted-foreground)));
}

.sa-side__profile-actions {
  display: flex;
  flex: 1;
  justify-content: flex-end;
  gap: 8px;
}

.sa-side__profile-actions button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  font-size: 18px;
  color: hsl(var(--foreground));
  cursor: default;
  background: transparent;
  border: none;
  border-radius: 8px;
}

.sa-side__profile-menu {
  position: absolute;
  bottom: 44px;
  left: 2px;
  z-index: 20;
  width: 132px;
  padding: 6px;
  background: hsl(var(--background));
  border: 1px solid hsl(var(--border));
  border-radius: 12px;
  box-shadow: 0 10px 30px hsl(0 0% 0% / 0.12);
}

.sa-side__profile-menu button {
  display: flex;
  align-items: center;
  width: 100%;
  height: 34px;
  gap: 8px;
  padding: 0 10px;
  font-size: 13px;
  color: hsl(var(--foreground));
  cursor: pointer;
  background: transparent;
  border: none;
  border-radius: 8px;
}

.sa-side__profile-menu button:hover {
  background: hsl(var(--foreground) / 0.06);
}

.sa-side__inner--collapsed {
  align-items: center;
}

.sa-side__inner--collapsed .sa-side__brand {
  width: 100%;
  flex-direction: column;
  height: auto;
  gap: 8px;
}

.sa-side__inner--collapsed .sa-side__collapse {
  margin-left: 0;
}

.sa-side__inner--collapsed .sa-side__nav {
  width: 100%;
  align-items: center;
}

.sa-side__inner--collapsed .sa-side__spacer {
  flex: 1;
  min-height: 20px;
}

.sa-side__inner--collapsed .sa-side__nav-item {
  justify-content: center;
  width: 42px;
  padding: 0;
}

.sa-side__inner--collapsed .sa-side__profile {
  justify-content: center;
  width: 100%;
}
</style>
