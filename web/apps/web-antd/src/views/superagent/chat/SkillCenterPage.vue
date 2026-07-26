<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';

import { IconifyIcon } from '@vben/icons';

import { message } from 'ant-design-vue';

import { skillInstallPath } from '#/api/superagent/skill-install';

type Fetcher = (url: string, opts?: RequestInit) => Promise<Response>;
type DetailFileName = 'SKILL.md' | 'manifest.json' | 'governance.md';

interface SkillEntry {
  activation?: Record<string, unknown>;
  allowed_tools?: null | string[];
  assets?: Array<Record<string, unknown>>;
  available?: boolean;
  context_policy?: {
    inject_body?: boolean;
    max_body_chars?: null | number;
    tool_optional?: boolean;
    trust_level?: string;
  };
  data_domains?: string[];
  description?: string;
  disabled_reason?: string;
  display_name?: string;
  enabled?: boolean;
  id?: string;
  license?: null | string;
  name: string;
  network_access?: string;
  network_allowlist?: string[];
  package?: string;
  path?: string;
  permission_codes?: string[];
  project?: string;
  requires_approval?: boolean;
  risk_level?: string;
  sandbox_profile?: null | string;
  schema_version?: number;
  scope?: string;
  security?: Record<string, unknown>;
  source?: string;
  version?: string;
}

interface DetailRow {
  label: string;
  tag?: boolean;
  value: string;
}

interface DetailRating {
  label: string;
  score: number;
}

interface DetailFile {
  content: string;
  icon: string;
  name: DetailFileName;
}

interface SkillProposalNotice {
  filename?: string;
  proposal_id?: string;
  skill_name?: string;
}

const props = defineProps<{
  fetcher: Fetcher;
  profileKey: string;
  project: string;
  projectTitle: string;
}>();

const emit = defineEmits<{
  (e: 'open-skill-proposals'): void;
}>();

const fileInput = ref<HTMLInputElement | null>(null);
const pageRef = ref<HTMLElement | null>(null);
const skills = ref<SkillEntry[]>([]);
const loading = ref(false);
const uploading = ref(false);
const query = ref('');
const activeTab = ref<'all' | 'custom' | 'platform' | 'project'>('all');
const selectedSkill = ref<null | SkillEntry>(null);
const activeDetailFile = ref<DetailFileName>('SKILL.md');
const latestProposal = ref<null | SkillProposalNotice>(null);

const platformProjects = new Set(['all', 'global', 'system']);
const icons = [
  'lucide:wand-sparkles',
  'lucide:file-text',
  'lucide:database',
  'lucide:workflow',
  'lucide:bar-chart-3',
  'lucide:shield-check',
  'lucide:brain-circuit',
  'lucide:terminal-square',
];

onMounted(loadSkills);
watch(
  () => [props.project, props.profileKey],
  () => {
    activeTab.value = 'all';
    selectedSkill.value = null;
    loadSkills();
  },
);

const platformSkills = computed(() =>
  skills.value.filter((item) => platformProjects.has(skillProject(item))),
);
const projectSkills = computed(() =>
  skills.value.filter((item) => skillProject(item) === props.project),
);
const customSkills = computed(() =>
  skills.value.filter((item) => item.source === 'custom'),
);

const visibleSkills = computed(() => {
  const q = query.value.trim().toLowerCase();
  return skills.value.filter((item) => {
    if (activeTab.value === 'platform' && !platformProjects.has(skillProject(item))) return false;
    if (activeTab.value === 'project' && skillProject(item) !== props.project) return false;
    if (activeTab.value === 'custom' && item.source !== 'custom') return false;
    if (!q) return true;
    return [
      item.name,
      item.display_name,
      item.description,
      item.package,
      item.project,
      ...(item.allowed_tools || []),
      ...(item.data_domains || []),
    ]
      .filter(Boolean)
      .some((part) => String(part).toLowerCase().includes(q));
  });
});

const detailTitle = computed(() =>
  selectedSkill.value ? skillTitle(selectedSkill.value) : '',
);
const detailScore = computed(() => {
  const skill = selectedSkill.value;
  if (!skill) return 0;
  let score = 5;
  if (skill.available === false || skill.enabled === false) score -= 2;
  if (skill.risk_level === 'high') score -= 1.2;
  if (skill.risk_level === 'medium') score -= 0.5;
  if (skill.requires_approval) score -= 0.3;
  if (!skill.description) score -= 0.4;
  return Math.max(2.8, Math.min(5, Number(score.toFixed(1))));
});
const detailRows = computed<DetailRow[][]>(() => {
  const skill = selectedSkill.value;
  if (!skill) return [[], []];
  return [
    [
      { label: '场景', tag: true, value: scopeLabel(skill) },
      { label: '描述', value: skillDesc(skill) },
      { label: '版本', value: skill.version || '0.1.0' },
      { label: '路径', value: skill.path || '--' },
    ],
    [
      { label: '来源类型', tag: true, value: sourceLabel(skill.source) },
      { label: '来源', value: skill.package || skill.source || '--' },
      { label: 'Slug', value: skill.name },
      { label: '授权', value: skill.license || '--' },
    ],
  ];
});
const detailMetrics = computed<DetailRow[]>(() => {
  const skill = selectedSkill.value;
  if (!skill) return [];
  return [
    {
      label: '安全校验',
      value:
        skill.available === false || skill.enabled === false
          ? '未通过'
          : skill.risk_level === 'high'
            ? '需复核'
            : '通过',
    },
    { label: '工具边界', value: toolsSummary(skill.allowed_tools) },
    { label: '数据域', value: countSummary(skill.data_domains, '项') },
    { label: '网络策略', value: networkLabel(skill.network_access) },
  ];
});
const detailRatings = computed<DetailRating[]>(() => {
  const skill = selectedSkill.value;
  if (!skill) return [];
  const available = skill.available !== false && skill.enabled !== false;
  const lowRisk = !skill.risk_level || skill.risk_level === 'low';
  return [
    { label: '边界清晰度', score: skill.allowed_tools === undefined ? 3 : 5 },
    { label: '可用状态', score: available ? 5 : 2 },
    { label: '风险控制', score: lowRisk ? 5 : skill.risk_level === 'medium' ? 4 : 3 },
  ];
});
const detailFiles = computed<DetailFile[]>(() => {
  const skill = selectedSkill.value;
  if (!skill) return [];
  return [
    {
      content: buildSkillMarkdown(skill),
      icon: 'lucide:file-text',
      name: 'SKILL.md',
    },
    {
      content: buildManifestJson(skill),
      icon: 'lucide:braces',
      name: 'manifest.json',
    },
    {
      content: buildGovernanceMarkdown(skill),
      icon: 'lucide:shield-check',
      name: 'governance.md',
    },
  ];
});
const activeDetailContent = computed(() => {
  return (
    detailFiles.value.find((item) => item.name === activeDetailFile.value)?.content ||
    detailFiles.value[0]?.content ||
    ''
  );
});

async function loadSkills() {
  loading.value = true;
  const qs = new URLSearchParams({ project: props.project });
  if (props.profileKey) qs.set('profile_key', props.profileKey);
  try {
    const r = await props.fetcher(`/v1/extensions/skills?${qs.toString()}`);
    const body = await r.json().catch(() => ({}));
    if (!r.ok) {
      message.error(body?.detail || '加载技能失败');
      skills.value = [];
    } else {
      skills.value = body?.data || [];
      if (selectedSkill.value) {
        selectedSkill.value =
          skills.value.find((item) => item.name === selectedSkill.value?.name) || null;
      }
    }
  } catch {
    message.error('加载技能失败，请稍后重试');
    skills.value = [];
  } finally {
    loading.value = false;
  }
}

function openCreate() {
  fileInput.value?.click();
}

function openSkillProposals() {
  emit('open-skill-proposals');
}

function proposalTitle(proposal: SkillProposalNotice) {
  return proposal.skill_name || proposal.filename || proposal.proposal_id || '未命名技能';
}

async function onSkillFileChange(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = '';
  if (!file) return;
  const fd = new FormData();
  fd.append('file', file, file.name);
  uploading.value = true;
  try {
    const r = await props.fetcher(
      skillInstallPath('/v1/admin/skills/install', props.project),
      {
        body: fd,
        method: 'POST',
      },
    );
    const body = await r.json().catch(() => ({}));
    if (!r.ok) {
      message.error(body?.detail || '创建技能失败');
    } else if (body?.proposal) {
      latestProposal.value = body.proposal;
      message.success(`已提交技能审查：${body.proposal.skill_name || body.proposal.filename || file.name}`);
    } else {
      latestProposal.value = null;
      message.success(`技能已创建：${body?.skill?.name || file.name}`);
    }
    await loadSkills();
  } catch {
    message.error('创建技能失败，请确认权限和技能包格式');
  } finally {
    uploading.value = false;
  }
}

function openDetail(skill: SkillEntry) {
  selectedSkill.value = skill;
  activeDetailFile.value = 'SKILL.md';
  requestAnimationFrame(() => pageRef.value?.scrollTo({ behavior: 'smooth', top: 0 }));
}

function closeDetail() {
  selectedSkill.value = null;
  requestAnimationFrame(() => pageRef.value?.scrollTo({ behavior: 'smooth', top: 0 }));
}

function addToAgent(skill: SkillEntry) {
  if (skill.available === false || skill.enabled === false) {
    message.warning(skill.disabled_reason || '该技能当前不可用');
    return;
  }
  message.success('当前 Agent 已可使用该技能');
}

function skillProject(skill: SkillEntry) {
  return (skill.project || 'all').trim() || 'all';
}

function skillTitle(skill: SkillEntry) {
  return skill.display_name || skill.name;
}

function skillDesc(skill: SkillEntry) {
  return skill.description || '该技能未提供描述，可在技能包 SKILL.md 中补充用途说明。';
}

function skillIcon(skill: SkillEntry) {
  let acc = 0;
  for (const ch of skill.name) acc += ch.charCodeAt(0);
  return icons[acc % icons.length]!;
}

function scopeLabel(skill: SkillEntry) {
  const project = skillProject(skill);
  if (platformProjects.has(project)) return '平台技能';
  if (project === props.project) return '项目技能';
  return project;
}

function sourceLabel(source?: string) {
  if (source === 'custom') return '自定义技能';
  if (source === 'builtin') return '内置技能';
  if (source === 'package') return '扩展包';
  return source || '--';
}

function riskLabel(risk?: string) {
  if (risk === 'high') return '高风险';
  if (risk === 'medium') return '中风险';
  return '低风险';
}

function availabilityText(skill: SkillEntry) {
  if (skill.available === false || skill.enabled === false) return skill.disabled_reason || '不可用';
  if (skill.requires_approval) return '需审批';
  return '可用';
}

function toolsSummary(tools?: null | string[]) {
  if (tools === undefined || tools === null) return '继承 Agent 权限';
  if (tools.length === 0) return '未声明';
  return `${tools.length} 项`;
}

function countSummary(values: undefined | string[], unit: string) {
  return values?.length ? `${values.length} ${unit}` : '未声明';
}

function networkLabel(access?: string) {
  if (!access || access === 'none') return '无外网访问';
  if (access === 'allowlist') return '白名单访问';
  if (access === 'full') return '允许外网';
  return access;
}

function listText(values?: null | string[], empty = '未声明') {
  if (values === undefined || values === null) return '继承 Agent 当前权限';
  return values.length ? values.join(', ') : empty;
}

function ratingStars(score: number) {
  return Array.from({ length: 5 }, (_, index) => index < score);
}

function buildSkillMarkdown(skill: SkillEntry) {
  return [
    '---',
    `schema_version: ${skill.schema_version || 1}`,
    `name: ${skill.name}`,
    `display_name: ${skillTitle(skill)}`,
    `version: ${skill.version || '0.1.0'}`,
    `package: ${skill.package || 'legacy'}`,
    `project: ${skillProject(skill)}`,
    `scope: ${skill.scope || 'global'}`,
    `risk_level: ${skill.risk_level || 'low'}`,
    `requires_approval: ${skill.requires_approval ? 'true' : 'false'}`,
    '---',
    '',
    `# ${skillTitle(skill)}`,
    '',
    skillDesc(skill),
    '',
    '## 能力边界',
    '',
    `- 场景：${scopeLabel(skill)}`,
    `- 可用状态：${availabilityText(skill)}`,
    `- 允许工具：${listText(skill.allowed_tools)}`,
    `- 数据域：${listText(skill.data_domains)}`,
    `- 权限码：${listText(skill.permission_codes)}`,
    '',
    '## 上下文策略',
    '',
    `- 注入正文：${skill.context_policy?.inject_body === false ? '否' : '是'}`,
    `- 工具可选：${skill.context_policy?.tool_optional ? '是' : '否'}`,
    `- 最大正文字符：${skill.context_policy?.max_body_chars ?? '未限制'}`,
    `- 信任级别：${skill.context_policy?.trust_level || 'system_configured'}`,
  ].join('\n');
}

function buildManifestJson(skill: SkillEntry) {
  return JSON.stringify(
    {
      activation: skill.activation || {},
      allowed_tools: skill.allowed_tools ?? null,
      assets: skill.assets || [],
      context_policy: skill.context_policy || {},
      data_domains: skill.data_domains || [],
      description: skill.description || '',
      display_name: skillTitle(skill),
      enabled: skill.enabled !== false,
      license: skill.license || null,
      name: skill.name,
      network_access: skill.network_access || 'none',
      network_allowlist: skill.network_allowlist || [],
      package: skill.package || 'legacy',
      path: skill.path || '',
      permission_codes: skill.permission_codes || [],
      project: skillProject(skill),
      requires_approval: Boolean(skill.requires_approval),
      risk_level: skill.risk_level || 'low',
      sandbox_profile: skill.sandbox_profile || null,
      schema_version: skill.schema_version || 1,
      scope: skill.scope || 'global',
      security: skill.security || {},
      source: skill.source || 'builtin',
      version: skill.version || '0.1.0',
    },
    null,
    2,
  );
}

function buildGovernanceMarkdown(skill: SkillEntry) {
  return [
    `# ${skillTitle(skill)} 治理摘要`,
    '',
    `- 可用状态：${availabilityText(skill)}`,
    `- 风险等级：${riskLabel(skill.risk_level)}`,
    `- 审批要求：${skill.requires_approval ? '需要审批' : '无需审批'}`,
    `- 沙箱配置：${skill.sandbox_profile || '未配置'}`,
    `- 网络访问：${networkLabel(skill.network_access)}`,
    `- 网络白名单：${listText(skill.network_allowlist)}`,
    '',
    '## 工具与数据',
    '',
    `- 允许工具：${listText(skill.allowed_tools)}`,
    `- 数据域：${listText(skill.data_domains)}`,
    `- 权限码：${listText(skill.permission_codes)}`,
    '',
    '## 安全信息',
    '',
    `- 签名状态：${String(skill.security?.signature_status || '未提供')}`,
    `- 资源文件：${skill.assets?.length ? `${skill.assets.length} 个` : '未声明'}`,
  ].join('\n');
}
</script>

<template>
  <section ref="pageRef" class="skp">
    <template v-if="selectedSkill">
      <section class="skd">
        <header class="skd__top">
          <button type="button" class="skd__back" @click="closeDetail">
            <IconifyIcon icon="lucide:chevron-left" />
            <span>{{ detailTitle }}</span>
          </button>
          <button type="button" class="skd__add" @click="addToAgent(selectedSkill)">
            <IconifyIcon icon="lucide:plus" />
            添加至 Agent
          </button>
        </header>

        <section class="skd__section">
          <h2>技能信息</h2>
          <div class="skd__info">
            <div v-for="(group, groupIndex) in detailRows" :key="groupIndex" class="skd__info-col">
              <div v-for="row in group" :key="row.label" class="skd__info-row">
                <span>{{ row.label }}</span>
                <b :class="{ 'skd__tag': row.tag }">{{ row.value }}</b>
              </div>
            </div>
          </div>
        </section>

        <section class="skd__section skd__report">
          <div class="skd__report-main">
            <div class="skd__section-title">
              <h2>技能治理报告</h2>
              <span>基于当前技能清单元数据生成</span>
            </div>
            <div class="skd__score">
              <strong>{{ detailScore }}</strong>
              <span>/ 总分 5.0</span>
            </div>
            <p>
              {{ detailTitle }} 当前{{ availabilityText(selectedSkill) }}，风险等级为{{
                riskLabel(selectedSkill.risk_level)
              }}。该报告用于快速确认技能可用性、工具边界、数据域和上下文策略，真实运行质量需结合后续执行记录评估。
            </p>
          </div>
          <div class="skd__report-side">
            <div v-for="metric in detailMetrics" :key="metric.label" class="skd__metric">
              <span>{{ metric.label }}</span>
              <b>{{ metric.value }}</b>
            </div>
            <div v-for="rating in detailRatings" :key="rating.label" class="skd__rating">
              <span>{{ rating.label }}</span>
              <div>
                <IconifyIcon
                  v-for="(filled, index) in ratingStars(rating.score)"
                  :key="index"
                  icon="lucide:star"
                  :class="{ 'skd__star--active': filled }"
                />
              </div>
            </div>
          </div>
        </section>

        <section class="skd__section">
          <h2>技能内容</h2>
          <div class="skd__content">
            <aside class="skd__tree">
              <div class="skd__folder">
                <IconifyIcon icon="lucide:folder-open" />
                <span>{{ selectedSkill.name }}</span>
              </div>
              <button
                v-for="file in detailFiles"
                :key="file.name"
                type="button"
                class="skd__file"
                :class="{ 'skd__file--active': activeDetailFile === file.name }"
                @click="activeDetailFile = file.name"
              >
                <IconifyIcon :icon="file.icon" />
                {{ file.name }}
              </button>
            </aside>
            <div class="skd__editor">
              <div class="skd__editor-tabs">
                <button
                  v-for="file in detailFiles"
                  :key="file.name"
                  type="button"
                  :class="{ 'skd__editor-tab--active': activeDetailFile === file.name }"
                  @click="activeDetailFile = file.name"
                >
                  {{ file.name }}
                  <IconifyIcon icon="lucide:x" />
                </button>
              </div>
              <pre class="skd__code"><code>{{ activeDetailContent }}</code></pre>
            </div>
          </div>
        </section>
      </section>
    </template>

    <template v-else>
      <header class="skp__header">
        <div class="skp__title-block">
          <div class="skp__title-row">
            <h1>技能中心</h1>
            <div class="skp__tabs" role="tablist" aria-label="技能中心分类">
              <button
                type="button"
                :class="{ 'skp__tab--active': activeTab === 'all' }"
                @click="activeTab = 'all'"
              >
                全部
              </button>
              <button
                type="button"
                :class="{ 'skp__tab--active': activeTab === 'platform' }"
                @click="activeTab = 'platform'"
              >
                平台技能
              </button>
              <button
                type="button"
                :class="{ 'skp__tab--active': activeTab === 'project' }"
                @click="activeTab = 'project'"
              >
                项目技能
              </button>
              <button
                type="button"
                :class="{ 'skp__tab--active': activeTab === 'custom' }"
                @click="activeTab = 'custom'"
              >
                自定义
              </button>
            </div>
          </div>
        </div>
        <div class="skp__actions">
          <button type="button" class="skp__review" @click="openSkillProposals">
            <IconifyIcon icon="lucide:shield-check" />
            审查队列
          </button>
          <button type="button" class="skp__create" :disabled="uploading" @click="openCreate">
            <IconifyIcon icon="lucide:pencil-line" />
            {{ uploading ? '创建中' : '创建技能' }}
          </button>
        </div>
        <input
          ref="fileInput"
          class="skp__file"
          type="file"
          accept=".skill,.zip"
          @change="onSkillFileChange"
        />
      </header>

      <div class="skp__toolbar">
        <label class="skp__search">
          <IconifyIcon icon="lucide:search" />
          <input v-model="query" type="search" placeholder="搜索技能" />
        </label>
        <div class="skp__summary">
          <span>全部 {{ skills.length }}</span>
          <span>平台 {{ platformSkills.length }}</span>
          <span>项目 {{ projectSkills.length }}</span>
          <span>自定义 {{ customSkills.length }}</span>
        </div>
      </div>

      <div v-if="latestProposal" class="skp__proposal-tip">
        <span>已提交技能审查：{{ proposalTitle(latestProposal) }}</span>
        <button type="button" @click="openSkillProposals">打开审查队列</button>
      </div>

      <div v-if="loading" class="skp__empty">加载技能中...</div>
      <div v-else-if="visibleSkills.length === 0" class="skp__empty">
        暂无匹配技能，可通过右上角创建技能上传 `.skill` 包。
      </div>
      <div v-else class="skp__grid">
        <article
          v-for="skill in visibleSkills"
          :key="skill.name"
          class="skp-card"
          :class="{ 'skp-card--disabled': skill.available === false || skill.enabled === false }"
          role="button"
          tabindex="0"
          @click="openDetail(skill)"
          @keydown.enter="openDetail(skill)"
          @keydown.space.prevent="openDetail(skill)"
        >
          <span class="skp-card__icon">
            <IconifyIcon :icon="skillIcon(skill)" />
          </span>
          <div class="skp-card__body">
            <div class="skp-card__title-row">
              <h2>{{ skillTitle(skill) }}</h2>
              <span>{{ scopeLabel(skill) }}</span>
            </div>
            <p>{{ skillDesc(skill) }}</p>
            <div class="skp-card__meta">
              <span>{{ skill.name }}</span>
              <span>{{ skill.version || '0.1.0' }}</span>
              <span>{{ riskLabel(skill.risk_level) }}</span>
              <span>{{ availabilityText(skill) }}</span>
            </div>
            <div class="skp-card__tags">
              <span v-if="skill.package">{{ skill.package }}</span>
              <span v-if="skill.source === 'custom'">自定义</span>
              <span v-if="skill.allowed_tools?.length">工具 {{ skill.allowed_tools.length }}</span>
              <span v-if="skill.data_domains?.length">数据域 {{ skill.data_domains.length }}</span>
            </div>
          </div>
        </article>
      </div>
    </template>
  </section>
</template>

<style scoped>
.skp {
  display: flex;
  flex: 1;
  min-width: 0;
  min-height: 0;
  flex-direction: column;
  padding: 42px 48px 36px;
  overflow-y: auto;
  color: hsl(var(--foreground));
}

.skp__header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 24px;
  margin-bottom: 28px;
}

.skp__title-row {
  display: flex;
  align-items: center;
  gap: 18px;
}

.skp__title-block h1 {
  margin: 0;
  font-size: 28px;
  font-weight: 650;
  line-height: 1.2;
}

.skp__tabs {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  width: fit-content;
  padding: 4px;
  background: hsl(var(--foreground) / 0.04);
  border-radius: 8px;
}

.skp__tabs button {
  height: 32px;
  padding: 0 14px;
  font-size: 14px;
  font-weight: 500;
  color: hsl(var(--foreground) / 0.62);
  cursor: pointer;
  background: transparent;
  border: none;
  border-radius: 6px;
}

.skp__tabs .skp__tab--active {
  color: hsl(var(--foreground));
  background: hsl(var(--background));
  box-shadow: 0 1px 4px hsl(0 0% 0% / 0.05);
}

.skp__actions {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 10px;
}

.skp__review,
.skp__create {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  height: 40px;
  padding: 0 18px;
  font-size: 14px;
  font-weight: 600;
  line-height: 1;
  color: hsl(var(--background));
  cursor: pointer;
  background: hsl(var(--foreground));
  border: 1px solid transparent;
  border-radius: 8px;
  box-shadow: none;
}

.skp__review {
  color: hsl(var(--foreground));
  background: hsl(var(--background));
  border-color: hsl(var(--foreground) / 0.12);
}

.skp__create:disabled {
  cursor: wait;
  opacity: 0.68;
}

.skp__file {
  display: none;
}

.skp__toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 24px;
}

.skp__search {
  display: flex;
  align-items: center;
  width: 220px;
  height: 40px;
  gap: 8px;
  padding: 0 12px;
  color: hsl(var(--foreground) / 0.45);
  border: 1px solid hsl(var(--foreground) / 0.1);
  border-radius: 8px;
}

.skp__search input {
  min-width: 0;
  flex: 1;
  color: hsl(var(--foreground));
  background: transparent;
  border: none;
  outline: none;
}

.skp__summary {
  display: flex;
  gap: 22px;
  font-size: 14px;
  color: hsl(var(--foreground) / 0.48);
}

.skp__proposal-tip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 12px 14px;
  margin: -10px 0 22px;
  font-size: 14px;
  color: hsl(var(--foreground) / 0.72);
  background: hsl(216 92% 97%);
  border: 1px solid hsl(216 75% 87%);
  border-radius: 8px;
}

.skp__proposal-tip span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.skp__proposal-tip button {
  flex: 0 0 auto;
  height: 32px;
  padding: 0 12px;
  font-size: 13px;
  font-weight: 600;
  color: hsl(216 82% 42%);
  cursor: pointer;
  background: hsl(var(--background));
  border: 1px solid hsl(216 75% 82%);
  border-radius: 8px;
}

.skp__grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(260px, 1fr));
  gap: 16px;
}

.skp-card {
  display: grid;
  grid-template-columns: 40px minmax(0, 1fr);
  gap: 14px;
  min-height: 138px;
  padding: 14px 16px;
  cursor: pointer;
  border: 1px solid hsl(var(--foreground) / 0.08);
  border-radius: 8px;
}

.skp-card:hover {
  background: hsl(var(--foreground) / 0.025);
}

.skp-card:hover h2,
.skp-card:focus-visible h2 {
  color: hsl(222 70% 48%);
}

.skp-card:focus-visible {
  outline: 2px solid hsl(222 88% 62% / 0.5);
  outline-offset: 2px;
}

.skp-card__icon {
  display: grid;
  width: 32px;
  height: 32px;
  place-items: center;
  color: hsl(222 42% 42%);
  background: hsl(226 82% 96%);
  border-radius: 8px;
}

.skp-card__body {
  min-width: 0;
}

.skp-card__title-row {
  display: flex;
  align-items: baseline;
  gap: 10px;
}

.skp-card h2 {
  min-width: 0;
  margin: 0;
  overflow: hidden;
  font-size: 18px;
  font-weight: 700;
  line-height: 1.35;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.skp-card__title-row span {
  flex: 0 0 auto;
  font-size: 12px;
  color: hsl(var(--foreground) / 0.42);
}

.skp-card p {
  display: -webkit-box;
  min-height: 43px;
  margin: 9px 0 13px;
  overflow: hidden;
  font-size: 14px;
  line-height: 1.55;
  color: hsl(var(--foreground) / 0.5);
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.skp-card__meta,
.skp-card__tags {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 14px;
  font-size: 12px;
  color: hsl(var(--foreground) / 0.45);
}

.skp-card__tags {
  margin-top: 10px;
}

.skp-card__tags span {
  padding: 2px 8px;
  background: hsl(var(--foreground) / 0.04);
  border-radius: 999px;
}

.skp-card--disabled {
  opacity: 0.52;
}

.skp__empty {
  padding: 80px 0;
  color: hsl(var(--foreground) / 0.45);
  text-align: center;
}

.skd {
  width: min(100%, 1460px);
  margin: 0 auto;
}

.skd__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
  margin-bottom: 34px;
}

.skd__back {
  display: inline-flex;
  align-items: center;
  min-width: 0;
  gap: 10px;
  padding: 0;
  font-size: 24px;
  font-weight: 700;
  color: hsl(var(--foreground));
  cursor: pointer;
  background: transparent;
  border: none;
}

.skd__back span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.skd__add {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  height: 44px;
  gap: 8px;
  padding: 0 20px;
  font-size: 15px;
  font-weight: 700;
  color: hsl(var(--background));
  cursor: pointer;
  background: hsl(var(--foreground));
  border: none;
  border-radius: 999px;
}

.skd__section {
  margin-bottom: 54px;
}

.skd__section h2,
.skd__section-title h2 {
  margin: 0;
  font-size: 22px;
  font-weight: 700;
  line-height: 1.35;
}

.skd__info {
  display: grid;
  grid-template-columns: minmax(0, 1.1fr) minmax(0, 0.9fr);
  gap: 84px;
  max-width: 1120px;
  margin-top: 24px;
}

.skd__info-col {
  display: grid;
  gap: 18px;
}

.skd__info-row {
  display: grid;
  grid-template-columns: 92px minmax(0, 1fr);
  align-items: start;
  gap: 22px;
  font-size: 14px;
}

.skd__info-row span {
  color: hsl(var(--foreground) / 0.45);
}

.skd__info-row b {
  min-width: 0;
  font-weight: 500;
  line-height: 1.7;
  word-break: break-word;
}

.skd__tag {
  width: fit-content;
  padding: 2px 10px;
  color: hsl(151 45% 32%);
  background: hsl(151 42% 93%);
  border-radius: 7px;
}

.skd__report {
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(360px, 0.85fr);
  gap: 72px;
  align-items: end;
}

.skd__section-title {
  display: flex;
  align-items: baseline;
  gap: 18px;
}

.skd__section-title span {
  font-size: 13px;
  color: hsl(var(--foreground) / 0.43);
}

.skd__score {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-top: 22px;
}

.skd__score strong {
  font-size: 35px;
  line-height: 1;
}

.skd__score span {
  font-size: 13px;
  color: hsl(var(--foreground) / 0.45);
}

.skd__report-main p {
  max-width: 760px;
  margin: 22px 0 0;
  font-size: 15px;
  line-height: 1.85;
  color: hsl(var(--foreground) / 0.76);
}

.skd__report-side {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 18px 40px;
}

.skd__metric,
.skd__rating {
  display: grid;
  grid-template-columns: 96px minmax(0, 1fr);
  align-items: center;
  gap: 12px;
  min-height: 24px;
  font-size: 14px;
}

.skd__metric span,
.skd__rating span {
  color: hsl(var(--foreground) / 0.45);
}

.skd__metric b {
  font-size: 16px;
  font-weight: 700;
}

.skd__rating div {
  display: flex;
  gap: 3px;
  color: hsl(var(--foreground) / 0.18);
}

.skd__star--active {
  color: hsl(36 100% 55%);
  fill: hsl(36 100% 55%);
}

.skd__content {
  display: grid;
  grid-template-columns: 280px minmax(0, 1fr);
  min-height: 560px;
  margin-top: 22px;
  overflow: hidden;
  border: 1px solid hsl(var(--foreground) / 0.1);
  border-radius: 16px;
}

.skd__tree {
  padding: 18px 16px;
  background: hsl(var(--foreground) / 0.015);
  border-right: 1px solid hsl(var(--foreground) / 0.08);
}

.skd__folder,
.skd__file {
  display: flex;
  align-items: center;
  width: 100%;
  min-width: 0;
  gap: 8px;
  font-size: 13px;
}

.skd__folder {
  margin-bottom: 10px;
  font-weight: 600;
}

.skd__folder span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.skd__file {
  height: 32px;
  padding: 0 8px 0 24px;
  color: hsl(var(--foreground) / 0.62);
  text-align: left;
  cursor: pointer;
  background: transparent;
  border: none;
  border-radius: 8px;
}

.skd__file:hover,
.skd__file--active {
  color: hsl(216 100% 50%);
  background: hsl(216 100% 97%);
}

.skd__editor {
  min-width: 0;
  background: hsl(var(--background));
}

.skd__editor-tabs {
  display: flex;
  height: 44px;
  overflow-x: auto;
  border-bottom: 1px solid hsl(var(--foreground) / 0.08);
}

.skd__editor-tabs button {
  display: inline-flex;
  align-items: center;
  height: 44px;
  gap: 10px;
  padding: 0 16px;
  font-size: 13px;
  color: hsl(var(--foreground) / 0.58);
  cursor: pointer;
  background: transparent;
  border: none;
  border-right: 1px solid hsl(var(--foreground) / 0.06);
}

.skd__editor-tab--active {
  color: hsl(216 100% 50%) !important;
  background: hsl(var(--background));
}

.skd__code {
  height: 516px;
  padding: 24px 28px;
  margin: 0;
  overflow: auto;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, 'Liberation Mono', monospace;
  font-size: 13px;
  line-height: 1.75;
  color: hsl(var(--foreground) / 0.82);
  white-space: pre-wrap;
}

@media (max-width: 1200px) {
  .skp {
    padding: 32px 28px;
  }

  .skp__grid,
  .skd__info,
  .skd__report {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .skd__report-side {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 760px) {
  .skp__header,
  .skp__toolbar,
  .skp__proposal-tip,
  .skd__top {
    align-items: flex-start;
    flex-direction: column;
  }

  .skp__actions {
    flex-wrap: wrap;
  }

  .skp__tabs {
    flex-wrap: wrap;
    gap: 4px;
  }

  .skp__title-row {
    align-items: flex-start;
    flex-direction: column;
  }

  .skp__grid,
  .skd__info,
  .skd__report,
  .skd__content {
    grid-template-columns: 1fr;
  }

  .skd__tree {
    border-right: none;
    border-bottom: 1px solid hsl(var(--foreground) / 0.08);
  }
}
</style>
