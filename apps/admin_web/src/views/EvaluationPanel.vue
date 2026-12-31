<script setup lang="ts">
import { ref, watch, onBeforeUnmount } from "vue";
import http from "../api/http";
import { showPanel } from "./trace-studio/day06Panel";
const props = defineProps<{runId?: string | null}>();
const modal = ref<HTMLDialogElement>();
let cancel: (() => void) | undefined;
function openPanel() {
  if (!modal.value) return;
  cancel?.();
  cancel = showPanel(modal.value, props.runId, async path => (await http.get(path)).data);
}
function closePanel() { cancel?.(); cancel=undefined; modal.value?.close(); }
watch(() => props.runId, closePanel);
onBeforeUnmount(closePanel);
</script>
<template>
  <button class="ghost" type="button" @click="openPanel">评测证据</button>
  <Teleport to="body">
    <dialog ref="modal" aria-label="评测证据" class="d06-panel" @close="closePanel"></dialog>
  </Teleport>
</template>
<style src="./trace-studio/day06Panel.css"></style>
