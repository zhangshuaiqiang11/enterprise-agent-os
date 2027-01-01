<script setup lang="ts">
defineProps<{ compact?: boolean }>()
</script>
<template>
  <span class="brand-lockup" :class="{ compact }" aria-label="Kyen OS">
    <span class="mark" aria-hidden="true">
      <svg viewBox="0 0 32 32" fill="none">
        <path d="M5 4h8v10L23 4h7L17 17l13 11h-9l-8-8v8H5z" fill="currentColor"/>
      </svg>
    </span>
    <span v-if="!compact" class="wordmark"><b>Kyen OS</b><small>企业 AI 运营平台</small></span>
  </span>
</template>
<style scoped>
.brand-lockup{display:inline-flex;align-items:center;gap:10px;color:var(--kyen-ink)}
.mark{display:grid;place-items:center;width:36px;height:36px;flex:none;color:white;background:linear-gradient(145deg,var(--kyen-brand),var(--kyen-brand-deep));border-radius:10px;box-shadow:0 3px 8px #285cf52e}
.mark svg{width:25px;height:25px}
.wordmark{display:grid;gap:1px;line-height:1.2;white-space:nowrap}
.wordmark b{font-size:20px;letter-spacing:-.7px;font-weight:750}
.wordmark small{font-size:11px;color:var(--kyen-muted);font-weight:500}
</style>
