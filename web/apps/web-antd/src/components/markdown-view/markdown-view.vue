<script lang="ts">
// 全局单例：highlight.js 主题 <style>（模块级，跨所有 MarkdownView 实例共享，避免重复创建）
let hljsStyleEl: HTMLStyleElement | null = null;
</script>

<script setup lang="ts">
import type { MarkdownViewProps } from './typing';

import { onMounted, onUnmounted, ref, watch } from 'vue';

import { MarkdownIt } from '@vben/plugins/markmap';
import { usePreferences } from '@vben/preferences';

import { useClipboard } from '@vueuse/core';
import hljs from 'highlight.js';

// highlight.js 主题随明暗切换：取 CSS 文本，运行时注入全局单例 <style>（不再静态固定 vs2015）
import githubDark from 'highlight.js/styles/github-dark.css?inline';
import githubLight from 'highlight.js/styles/github.css?inline';

// 包裹层(.md-wrap)是 display:contents，外部传入的 class/style 不能落它上面（否则失效，伤 yudao）。
// 关掉自动透传，手动把 $attrs 绑到内层 .markdown-view，保持与旧单根一致。
defineOptions({ inheritAttrs: false });
const props = defineProps<MarkdownViewProps>();
const { copy } = useClipboard();
const { isDark } = usePreferences();
const contentRef = ref<HTMLElement | null>(null);

function esc(s: string) {
  return s
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll('\'', '&#39;');
}

const md = new MarkdownIt({
  linkify: true, // 自动把裸 URL 变链接（标讯原文链接常见）；不开 breaks 以免改动 yudao 端既有渲染
  highlight(str: string, lang: string) {
    const language = lang && hljs.getLanguage(lang) ? lang : '';
    let body: string;
    if (language) {
      try {
        body = hljs.highlight(str, { language, ignoreIllegals: true }).value;
      } catch {
        body = esc(str);
      }
    } else {
      body = esc(str);
    }
    // 代码头：语言标签 + 复制按钮（必须以 <pre 开头，否则 markdown-it 会再包一层 pre/code）。
    // 复制读 data-code，浏览器读 dataset 时自动解码实体还原原文；不再用全局 #copy id（多块碰撞）。
    return (
      `<pre class="md-code"><div class="md-code__bar">` +
      `<span class="md-code__lang">${esc(language) || 'text'}</span>` +
      `<button class="md-code__copy" type="button" data-code='${esc(str)}'>复制</button>` +
      `</div><code class="hljs">${body}</code></pre>`
    );
  },
});

// 图片懒加载（解码异步）；点击放大走下方灯箱
const _img = md.renderer.rules.image;
md.renderer.rules.image = (tokens, idx, options, env, self) => {
  const token = tokens[idx];
  token?.attrSet('loading', 'lazy');
  token?.attrSet('decoding', 'async');
  return _img
    ? _img(tokens, idx, options, env, self)
    : self.renderToken(tokens, idx, options);
};

const lightbox = ref(''); // 图片灯箱当前 src

// 流式期自适应节流渲染：内容越大 markdown 解析越贵 → 加大节流间隔，抑制大报表逐 token 重解析卡顿；
// 小回答仍 60ms 保持顺滑（与原行为一致）；尾随 timer 兜底，最终态一定会完整渲染。
const renderedMarkdown = ref('');
let renderTimer: null | ReturnType<typeof setTimeout> = null;
let lastRenderAt = 0;
function scheduleRender() {
  const text = props.content || '';
  const delay = text.length > 6000 ? 150 : (text.length > 2500 ? 100 : 60);
  if (renderTimer) return; // 已有排队渲染，落到它统一渲染最新内容（含最终态）
  const since = performance.now() - lastRenderAt;
  if (since >= delay) {
    lastRenderAt = performance.now();
    renderedMarkdown.value = md.render(text);
  } else {
    renderTimer = globalThis.setTimeout(() => {
      renderTimer = null;
      lastRenderAt = performance.now();
      renderedMarkdown.value = md.render(props.content || '');
    }, delay - since);
  }
}
watch(() => props.content, scheduleRender, { immediate: true });
onUnmounted(() => {
  if (renderTimer) clearTimeout(renderTimer);
});

// highlight.js 主题随明暗切换（hljsStyleEl 为模块级单例，见上方 <script> 块）
function applyHljsTheme(dark: boolean) {
  if (typeof document === 'undefined') return;
  if (!hljsStyleEl) {
    hljsStyleEl = document.querySelector('style#hljs-theme');
    if (!hljsStyleEl) {
      hljsStyleEl = document.createElement('style');
      hljsStyleEl.id = 'hljs-theme';
      document.head.append(hljsStyleEl);
    }
  }
  hljsStyleEl.textContent = dark ? githubDark : githubLight;
}
watch(isDark, (d) => applyHljsTheme(d), { immediate: true });

onMounted(() => {
  // 委托复制：点代码头复制按钮 → 复制该块原文
  contentRef.value?.addEventListener('click', (e: any) => {
    const btn = e.target?.closest?.('.md-code__copy');
    if (btn) {
      copy(btn.dataset.code || '');
      // 按钮态反馈「已复制 ✓」1.4s 后复原：比全局 toast 更轻、更即时（对标 ChatGPT/Claude）
      if (!btn.dataset.label) btn.dataset.label = btn.textContent || '复制';
      btn.textContent = '已复制 ✓';
      btn.classList.add('md-code__copy--done');
      globalThis.setTimeout(() => {
        btn.textContent = btn.dataset.label || '复制';
        btn.classList.remove('md-code__copy--done');
      }, 1400);
      return;
    }
    if (e.target?.tagName === 'IMG' && e.target.src) {
      lightbox.value = e.target.src; // 点图放大
    }
  });
});
</script>

<template>
  <div class="md-wrap">
    <div
      ref="contentRef"
      class="markdown-view"
      v-bind="$attrs"
      v-dompurify-html="renderedMarkdown"
    ></div>
    <div v-if="lightbox" class="md-lightbox" @click="lightbox = ''">
      <img :src="lightbox" alt="预览图" />
    </div>
  </div>
</template>

<style lang="scss">
/* 包裹层不生成盒子，零布局影响；仅用于容纳灯箱层 + 单根属性透传 */
.md-wrap {
  display: contents;
}

/* 图片灯箱：点图全屏遮罩预览，点遮罩关闭 */
.md-lightbox {
  position: fixed;
  inset: 0;
  z-index: 1000;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 32px;
  cursor: zoom-out;
  background: rgb(0 0 0 / 80%);
}

.md-lightbox img {
  max-width: 100%;
  max-height: 100%;
  object-fit: contain;
  border-radius: 6px;
}

.markdown-view img {
  max-width: 100%;
  cursor: zoom-in;
  border-radius: 6px;
}

.markdown-view {
  max-width: 100%;

  /* 完整字体栈（对标 ArkClaw）：原来只写 'PingFang SC' 无后备，Windows/Android 上
     直接落到浏览器默认字体（团队主力是 Windows —— 实际一直是错的字体） */
  font-family:
    Roboto, Helvetica, 'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei',
    Arial, sans-serif;

  /* 正文 16px/24px（对标 ArkClaw chatkit；原 0.95rem/1.6rem ≈ 15.2/25.6） */
  font-size: 16px;
  font-weight: 400;
  line-height: 24px;
  color: hsl(var(--foreground));
  text-align: left;
  letter-spacing: 0;

  pre {
    position: relative;
  }

  /* 代码块：头部（语言标签 + 复制）+ 主体；覆盖旧的固定宽度，改自适应 + 横向滚动 */
  .md-code {
    margin: 8px 0 16px;
    overflow: hidden;
    border: 1px solid hsl(var(--border));
    border-radius: 8px;
  }

  .md-code__bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 4px 10px;
    font-size: 12px;
    color: hsl(var(--muted-foreground));
    background: hsl(var(--muted));
  }

  .md-code__lang {
    text-transform: uppercase;
    letter-spacing: 0.04em;
  }

  .md-code__copy {
    padding: 0;
    font-size: 12px;
    color: inherit;
    cursor: pointer;
    background: none;
    border: none;
  }

  .md-code__copy:hover {
    color: hsl(var(--primary));
  }

  .md-code__copy--done {
    font-weight: 600;
    color: hsl(var(--primary));
  }

  .md-code code.hljs {
    display: block;
    width: auto;
    padding: 10px 12px;
    margin: 0;
    overflow-x: auto;
    border-radius: 0;
  }

  /* 表格（标讯统计答案常见）：边框 + 斑马纹 + 横向滚动，宽表不溢出；
     超高表(>70vh)内部纵向滚动，配合下面 sticky 表头 */
  table {
    display: block;
    width: max-content;
    max-width: 100%;
    max-height: 70vh;
    margin: 10px 0;
    overflow: auto;
    border-collapse: collapse;
  }

  th,
  td {
    padding: 6px 12px;
    border: 1px solid hsl(var(--border));
  }

  th {
    font-weight: 600;
    background: hsl(var(--muted));
  }

  /* 表头常驻（M1）：长表纵向滚动时列名不丢。th 已有 muted 底避免内容穿透；
     border-collapse 下 sticky 会吃掉下边框，用 inset shadow 补一条分隔线 */
  thead th {
    position: sticky;
    top: 0;
    z-index: 1;
    box-shadow: inset 0 -1px 0 hsl(var(--border));
  }

  tbody tr:nth-child(even) {
    background: hsl(var(--muted) / 0.4);
  }

  tbody tr:hover {
    background: hsl(var(--primary) / 0.06);
  }

  /* 段距 12px（对标 ArkClaw chatkit 的块间距节奏；原 3px 过挤）；末段不留尾距 */
  p {
    margin: 0 0 12px;
  }

  p:last-child {
    margin-bottom: 0;
  }

  /* 标题通用格式 */
  h1,
  h2,
  h3,
  h4,
  h5,
  h6 {
    margin: 24px 0 8px;
    font-weight: 600;
    color: hsl(var(--foreground));
  }

  h1 {
    font-size: 22px;
    line-height: 32px;
  }

  h2 {
    font-size: 20px;
    line-height: 30px;
  }

  h3 {
    font-size: 18px;
    line-height: 28px;
  }

  h4 {
    font-size: 16px;
    line-height: 26px;
  }

  h5 {
    font-size: 16px;
    line-height: 24px;
  }

  h6 {
    font-size: 16px;
    line-height: 24px;
  }

  /* 列表（有序，无序） */
  ul,
  ol {
    padding: 0;
    margin: 0 0 8px;
    font-size: 16px;
    line-height: 24px;
    color: hsl(var(--foreground)); // var(--color-CG600);
  }

  li {
    margin: 4px 0 0 20px;
    margin-bottom: 1rem;
  }

  ol > li {
    margin-bottom: 1rem;
    list-style-type: decimal;
    // 表达式,修复有序列表序号展示不全的问题
    // &:nth-child(n + 10) {
    //     margin-left: 30px;
    // }

    // &:nth-child(n + 100) {
    //     margin-left: 30px;
    // }
  }

  ul > li {
    margin-right: 11px;
    margin-bottom: 1rem;
    font-size: 16px;
    line-height: 24px;
    color: hsl(var(--foreground)); // var(--color-G900);
    list-style-type: disc;
  }

  ol ul,
  ol ul > li,
  ul ul,
  ul ul li {
    margin-bottom: 1rem;
    margin-left: 6px;
    // list-style: circle;
    font-size: 16px;
    list-style: none;
  }

  ul ul ul,
  ul ul ul li,
  ol ol,
  ol ol > li,
  ol ul ul,
  ol ul ul > li,
  ul ol,
  ul ol > li {
    list-style: square;
  }
}
</style>
