<script setup lang="ts">
import { computed } from 'vue'
const props = defineProps<{ name: string; identity?: string }>()
const initial = computed(() => Array.from(props.name.trim())[0]?.toUpperCase() || '账')
const tone = computed(() => {
  const text = props.identity || props.name
  let hash = 0
  for (const char of text) hash = (hash * 31 + char.codePointAt(0)!) >>> 0
  return hash % 3
})
</script>
<template>
  <span class="account-avatar" :class="'tone-' + tone" aria-hidden="true">
    <span>{{ initial }}</span>
  </span>
</template>
<style scoped>
.account-avatar{position:relative;isolation:isolate;display:grid;place-items:center;overflow:hidden;flex:none;width:34px;height:34px;border-radius:50%;background:linear-gradient(145deg,#4678ff,#2146bd);color:white;font-weight:650;font-size:15px;border:1px solid #ffffff80;box-shadow:0 0 0 2px #e5edff}
.account-avatar::before,.account-avatar::after{content:"";position:absolute;z-index:-1;border:1px solid #ffffff35;border-radius:50%;width:35px;height:35px;right:-19px;bottom:-20px}
.account-avatar::after{width:48px;height:48px;right:-25px;bottom:-26px}
.tone-1{background:linear-gradient(145deg,#4874e5,#3247a3)}
.tone-2{background:linear-gradient(145deg,#3179dc,#2848b7)}
</style>
