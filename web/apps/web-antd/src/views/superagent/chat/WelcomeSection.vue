<script setup lang="ts">
// 欢迎态（空会话）：居中大标题 `{headline} | {sub}`。引导 pills 在 ChatComposer 内。
defineProps<{
  headline: string;
  sub: string;
}>();
</script>

<template>
  <section class="sa-welcome" aria-labelledby="sa-welcome-title">
    <h1 id="sa-welcome-title" class="sa-welcome__title">
      {{ headline }}
      <span class="sa-welcome__sep">|</span>
      {{ sub }}
    </h1>
  </section>
</template>

<style scoped>
.sa-welcome {
  text-align: center;
}
/* ArkClaw 欢迎标题节奏：大字 + 常规字重（fw400），分隔点弱化 */
.sa-welcome__title {
  margin: 0;
  font-size: clamp(30px, 3.3vw, 46px);
  font-weight: 400;
  line-height: 1.24;
  color: hsl(var(--foreground));
}
.sa-welcome__sep {
  margin: 0 10px;
  font-weight: 300;
  color: var(--sa-text-3, hsl(var(--muted-foreground)));
}
@media (max-width: 640px) {
  .sa-welcome__title {
    font-size: 22px;
  }
}
</style>
