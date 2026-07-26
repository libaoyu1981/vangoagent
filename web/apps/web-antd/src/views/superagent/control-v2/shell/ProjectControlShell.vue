<script setup lang="ts">
import { computed } from 'vue';
import { RouterLink, RouterView, useRoute } from 'vue-router';

import { Card as ACard, Tag as ATag } from 'ant-design-vue';

import { CONTROL_VIEW_META, type ControlView } from '../../control/controlLabels';
import { CONTROL_ROUTE_RECORDS, CONTROL_SECTIONS, controlSectionForView } from '../../control/controlRoutes';
import { useControlV2ScrollRestoration } from '../composables/useControlV2ScrollRestoration';
import {
  CONTROL_V2_EXTENDED_NAV_SECTIONS,
  type ControlV2ExtendedView,
} from '../routes/extendedRegistry';
import RouteErrorBoundary from './RouteErrorBoundary.vue';

const route = useRoute();
useControlV2ScrollRestoration(route);

// P2x-R0:扩展视图(observe/evaluate/release)以 route.meta 驱动上下文与分区,不进 17 视图权威。
const isExtended = computed(() => route.meta.controlV2Extended === true);
const activeView = computed(() => (route.meta.controlView as ControlView | undefined) || 'overview');
const activeExtendedView = computed(
  () => route.meta.extendedView as ControlV2ExtendedView | undefined,
);
const activeSection = computed(() =>
  isExtended.value
    ? (route.meta.extendedSection as string)
    : controlSectionForView(activeView.value),
);
const activeMeta = computed(() =>
  isExtended.value
    ? { title: String(route.meta.title ?? ''), desc: String(route.meta.desc ?? '') }
    : CONTROL_VIEW_META[activeView.value],
);
const navSections = computed(() => CONTROL_SECTIONS);
const extendedNavSections = computed(() => CONTROL_V2_EXTENDED_NAV_SECTIONS);
// 路由 name 以 CONTROL_ROUTE_RECORDS 为唯一权威来源,禁止再手工拼接
const routeNameByView = Object.fromEntries(
  CONTROL_ROUTE_RECORDS.map((record) => [record.meta.controlView, record.name]),
) as Record<ControlView, string>;
const projectKey = computed(() => {
  const raw = route.query.project;
  return typeof raw === 'string' ? raw : '';
});
const profileKey = computed(() => {
  const raw = route.query.profile;
  return typeof raw === 'string' ? raw : '';
});
</script>

<template>
  <section class="control-v2-shell" aria-labelledby="control-v2-title">
    <ACard class="control-v2-shell__context" :bordered="false">
      <div class="control-v2-shell__context-main">
        <div>
          <p class="control-v2-shell__eyebrow">VangoAgent 控制台 v2</p>
          <h1 id="control-v2-title">{{ activeMeta.title }}</h1>
          <p>{{ activeMeta.desc }}</p>
        </div>
        <div class="control-v2-shell__status">
          <ATag v-if="projectKey" color="blue">项目:{{ projectKey }}</ATag>
          <ATag v-if="profileKey">Profile:{{ profileKey }}</ATag>
          <ATag>灰度验证中</ATag>
        </div>
      </div>
    </ACard>

    <div class="control-v2-shell__layout">
      <nav class="control-v2-shell__nav" aria-label="VangoAgent Control v2 navigation">
        <section v-for="section in navSections" :key="section.key" class="control-v2-shell__nav-section">
          <h2>{{ section.label }}</h2>
          <p>{{ section.desc }}</p>
          <RouterLink
            v-for="view in section.views"
            :key="view"
            class="control-v2-shell__nav-link"
            :class="{ 'control-v2-shell__nav-link--active': !isExtended && activeView === view }"
            :aria-current="!isExtended && activeView === view ? 'page' : undefined"
            :to="{ name: routeNameByView[view], query: route.query }"
          >
            <span>{{ CONTROL_VIEW_META[view].title }}</span>
          </RouterLink>
        </section>
        <section
          v-for="section in extendedNavSections"
          :key="section.key"
          class="control-v2-shell__nav-section"
          :data-extended-section="section.key"
        >
          <h2>{{ section.label }}</h2>
          <p>{{ section.desc }}</p>
          <RouterLink
            v-for="view in section.views"
            :key="view.key"
            class="control-v2-shell__nav-link"
            :class="{ 'control-v2-shell__nav-link--active': activeExtendedView === view.key }"
            :aria-current="activeExtendedView === view.key ? 'page' : undefined"
            :to="{ name: view.name, query: route.query }"
          >
            <span>{{ view.title }}</span>
          </RouterLink>
        </section>
      </nav>

      <section class="control-v2-shell__content" :data-section="activeSection" aria-label="Control v2 route content">
        <RouteErrorBoundary>
          <RouterView v-slot="{ Component }">
            <Suspense>
              <component :is="Component" />
              <template #fallback>
                <div class="control-v2-shell__loading" role="status" aria-live="polite">加载视图…</div>
              </template>
            </Suspense>
          </RouterView>
        </RouteErrorBoundary>
      </section>
    </div>
  </section>
</template>

<style scoped>
.control-v2-shell {
  box-sizing: border-box;
  display: grid;
  gap: 16px;
  padding: 16px;
}

.control-v2-shell__context-main {
  display: flex;
  gap: 16px;
  justify-content: space-between;
}

.control-v2-shell__eyebrow {
  margin: 0 0 4px;
  font-size: 12px;
  color: hsl(var(--muted-foreground));
  text-transform: uppercase;
}

.control-v2-shell__context h1 {
  margin: 0;
  font-size: 20px;
  font-weight: 650;
}

.control-v2-shell__context p {
  margin: 4px 0 0;
}

.control-v2-shell__status {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: flex-start;
  justify-content: flex-end;
}

.control-v2-shell__layout {
  display: grid;
  grid-template-columns: minmax(220px, 280px) minmax(0, 1fr);
  gap: 16px;
}

.control-v2-shell__nav {
  position: sticky;
  top: 16px;
  display: grid;
  gap: 12px;
  align-self: start;
  /* 侧栏在扩展分区后可能很高:自身有界滚动,避免撑高整壳而影响页面级滚动恢复 */
  max-height: calc(100vh - 32px);
  overflow-y: auto;
  scrollbar-gutter: stable;
}

.control-v2-shell__nav-section {
  display: grid;
  gap: 6px;
  padding: 12px;
  background: hsl(var(--card));
  border: 1px solid hsl(var(--border));
  border-radius: 12px;
}

.control-v2-shell__nav-section h2 {
  margin: 0;
  font-size: 14px;
  font-weight: 650;
}

.control-v2-shell__nav-section p {
  margin: 0 0 4px;
  font-size: 12px;
  color: hsl(var(--muted-foreground));
}

.control-v2-shell__nav-link {
  display: flex;
  gap: 8px;
  align-items: center;
  justify-content: space-between;
  min-height: 36px;
  padding: 6px 8px;
  color: inherit;
  text-decoration: none;
  border-radius: 8px;
}

.control-v2-shell__nav-link:hover {
  background: hsl(var(--accent) / 60%);
}

.control-v2-shell__nav-link:focus-visible {
  outline: 2px solid hsl(var(--primary));
  outline-offset: 2px;
}

.control-v2-shell__nav-link--active {
  font-weight: 600;
  color: hsl(var(--accent-foreground));
  background: hsl(var(--accent));
}

.control-v2-shell__content {
  min-width: 0;
}

.control-v2-shell__loading {
  min-height: 160px;
  padding: 24px;
}

@media (max-width: 900px) {
  .control-v2-shell__context-main,
  .control-v2-shell__layout {
    grid-template-columns: 1fr;
  }

  .control-v2-shell__context-main {
    display: grid;
  }

  .control-v2-shell__nav {
    position: static;
  }
}
</style>
