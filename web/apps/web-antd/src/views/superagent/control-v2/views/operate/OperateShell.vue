<script setup lang="ts">
import { computed } from 'vue';
import { RouterLink, RouterView, useRoute } from 'vue-router';

import { Card as ACard, Tag as ATag } from 'ant-design-vue';

import { useControlV2ScrollRestoration } from '../../composables/useControlV2ScrollRestoration';
import {
  CONTROL_V2_OPERATE_NAV_SECTIONS,
  type ControlV2OperateView,
} from '../../routes/operate';
import RouteErrorBoundary from '../../shell/RouteErrorBoundary.vue';

const route = useRoute();
useControlV2ScrollRestoration(route);

const navSections = computed(() => CONTROL_V2_OPERATE_NAV_SECTIONS);
const activeView = computed(() => route.meta.operateView as ControlV2OperateView | undefined);
const activeTitle = computed(() => String(route.meta.title ?? '平台 Operate'));
const activeSection = computed(() =>
  navSections.value.find((section) =>
    section.views.some((view) => view.key === activeView.value),
  ),
);
</script>

<template>
  <section
    class="control-v2-operate-shell"
    data-testid="control-v2-operate-shell"
    aria-labelledby="control-v2-operate-title"
  >
    <ACard class="control-v2-operate-shell__context" :bordered="false">
      <div class="control-v2-operate-shell__context-main">
        <div>
          <p class="control-v2-operate-shell__eyebrow">VangoAgent 平台 Operate（只读接线证明）</p>
          <nav class="control-v2-operate-shell__breadcrumb" aria-label="面包屑">
            <ol>
              <li>平台 Operate</li>
              <li v-if="activeSection">{{ activeSection.label }}</li>
              <li aria-current="page">{{ activeTitle }}</li>
            </ol>
          </nav>
          <h1 id="control-v2-operate-title">{{ activeTitle }}</h1>
        </div>
        <div class="control-v2-operate-shell__status">
          <ATag color="blue">平台聚合</ATag>
          <ATag>灰度验证中</ATag>
        </div>
      </div>
    </ACard>

    <div class="control-v2-operate-shell__layout">
      <nav class="control-v2-operate-shell__nav" aria-label="VangoAgent Operate navigation">
        <section
          v-for="section in navSections"
          :key="section.key"
          class="control-v2-operate-shell__nav-section"
          :data-operate-section="section.key"
        >
          <h2>{{ section.label }}</h2>
          <p>{{ section.desc }}</p>
          <RouterLink
            v-for="view in section.views"
            :key="view.key"
            class="control-v2-operate-shell__nav-link"
            :class="{ 'control-v2-operate-shell__nav-link--active': activeView === view.key }"
            :aria-current="activeView === view.key ? 'page' : undefined"
            :to="{ name: view.name, query: route.query }"
          >
            <span>{{ view.title }}</span>
          </RouterLink>
        </section>
      </nav>

      <section
        class="control-v2-operate-shell__content"
        :data-operate-active="activeView"
        aria-label="Operate route content"
      >
        <RouteErrorBoundary>
          <RouterView v-slot="{ Component }">
            <Suspense>
              <component :is="Component" />
              <template #fallback>
                <div class="control-v2-operate-shell__loading" role="status" aria-live="polite">加载视图…</div>
              </template>
            </Suspense>
          </RouterView>
        </RouteErrorBoundary>
      </section>
    </div>
  </section>
</template>

<style scoped>
.control-v2-operate-shell {
  box-sizing: border-box;
  display: grid;
  gap: 16px;
  padding: 16px;
}

.control-v2-operate-shell__context-main {
  display: flex;
  gap: 16px;
  justify-content: space-between;
}

.control-v2-operate-shell__eyebrow {
  margin: 0 0 4px;
  font-size: 12px;
  color: hsl(var(--muted-foreground));
  text-transform: uppercase;
}

.control-v2-operate-shell__breadcrumb ol {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 0;
  padding: 0;
  font-size: 12px;
  color: hsl(var(--muted-foreground));
  list-style: none;
}

.control-v2-operate-shell__breadcrumb li + li::before {
  margin-right: 6px;
  content: '/';
}

.control-v2-operate-shell__context h1 {
  margin: 8px 0 0;
  font-size: 20px;
  font-weight: 650;
}

.control-v2-operate-shell__status {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: flex-start;
  justify-content: flex-end;
}

.control-v2-operate-shell__layout {
  display: grid;
  grid-template-columns: minmax(220px, 280px) minmax(0, 1fr);
  gap: 16px;
}

.control-v2-operate-shell__nav {
  position: sticky;
  top: 16px;
  display: grid;
  gap: 12px;
  align-self: start;
  /* 与项目控制台壳一致:侧栏有界滚动,避免撑高整壳影响页面级滚动 */
  max-height: calc(100vh - 32px);
  overflow-y: auto;
  scrollbar-gutter: stable;
}

.control-v2-operate-shell__nav-section {
  display: grid;
  gap: 6px;
  padding: 12px;
  background: hsl(var(--card));
  border: 1px solid hsl(var(--border));
  border-radius: 12px;
}

.control-v2-operate-shell__nav-section h2 {
  margin: 0;
  font-size: 14px;
  font-weight: 650;
}

.control-v2-operate-shell__nav-section p {
  margin: 0 0 4px;
  font-size: 12px;
  color: hsl(var(--muted-foreground));
}

.control-v2-operate-shell__nav-link {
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

.control-v2-operate-shell__nav-link:hover {
  background: hsl(var(--accent) / 60%);
}

.control-v2-operate-shell__nav-link:focus-visible {
  outline: 2px solid hsl(var(--primary));
  outline-offset: 2px;
}

.control-v2-operate-shell__nav-link--active {
  font-weight: 600;
  color: hsl(var(--accent-foreground));
  background: hsl(var(--accent));
}

.control-v2-operate-shell__content {
  min-width: 0;
}

.control-v2-operate-shell__loading {
  min-height: 160px;
  padding: 24px;
}

@media (max-width: 900px) {
  .control-v2-operate-shell__context-main,
  .control-v2-operate-shell__layout {
    grid-template-columns: 1fr;
  }

  .control-v2-operate-shell__context-main {
    display: grid;
  }

  .control-v2-operate-shell__nav {
    position: static;
  }
}
</style>
