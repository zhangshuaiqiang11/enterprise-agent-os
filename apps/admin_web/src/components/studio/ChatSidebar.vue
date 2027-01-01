<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";

import type { Row } from "../../types/studio";

import { ago, chatStatus, roleLabel } from "../../utils/studioChat";

const props = defineProps<{
  threads: Row[];
  active: string;
  busy: boolean;
  open: boolean;
}>();

const emit = defineEmits<{
  create: [];
  select: [id: string];
  remove: [ids: string[]];
  clear: [];
}>();

const query = defineModel<string>("query", { required: true });

const managing = ref(false);
const pickedIds = ref<Set<string>>(new Set());
const confirmingClear = ref(false);
let clearTimer: ReturnType<typeof setTimeout> | null = null;

function resetConfirm() {
  confirmingClear.value = false;
  if (clearTimer) {
    clearTimeout(clearTimer);
    clearTimer = null;
  }
}

onBeforeUnmount(resetConfirm);

watch(
  () => props.threads,
  (rows) => {
    const valid = new Set(rows.map((r) => r.id));
    const next = new Set([...pickedIds.value].filter((id) => valid.has(id)));
    if (next.size !== pickedIds.value.size) {
      pickedIds.value = next;
    }
    if (!rows.length) {
      managing.value = false;
      resetConfirm();
    }
  }
);

const pickedCount = computed(() => pickedIds.value.size);

const allPicked = computed(
  () =>
    props.threads.length > 0 &&
    props.threads.every((row) => pickedIds.value.has(row.id))
);

function toggleManage() {
  managing.value = !managing.value;
  pickedIds.value = new Set();
  resetConfirm();
}

function toggleOne(id: string) {
  const next = new Set(pickedIds.value);
  if (next.has(id)) {
    next.delete(id);
  } else {
    next.add(id);
  }
  pickedIds.value = next;
  resetConfirm();
}

function toggleAll() {
  if (allPicked.value) {
    pickedIds.value = new Set();
  } else {
    pickedIds.value = new Set(props.threads.map((r) => r.id));
  }
  resetConfirm();
}

function deleteSelected() {
  if (!pickedIds.value.size) return;
  const ids = [...pickedIds.value];
  pickedIds.value = new Set();
  resetConfirm();
  emit("remove", ids);
}

function handleClear() {
  if (!confirmingClear.value) {
    confirmingClear.value = true;
    clearTimer = setTimeout(resetConfirm, 3500);
    return;
  }
  resetConfirm();
  pickedIds.value = new Set();
  managing.value = false;
  emit("clear");
}
</script>

<template>
  <aside class="chat-side" :class="{ open }">
    <div class="side-top">
      <button
        class="new-chat"
        type="button"
        @click="emit('create')"
      >
        新对话
      </button>

      <button
        v-if="threads.length || managing"
        class="manage-btn"
        :class="{ on: managing }"
        type="button"
        @click="toggleManage"
      >
        {{ managing ? "完成" : "管理" }}
      </button>
    </div>

    <div v-if="managing" class="batch-bar">
      <button
        type="button"
        class="batch-btn"
        :disabled="busy || !threads.length"
        @click="toggleAll"
      >
        {{ allPicked ? "取消全选" : "全选" }}
      </button>

      <button
        type="button"
        class="batch-btn danger"
        :disabled="busy || !pickedCount"
        @click="deleteSelected"
      >
        删除{{ pickedCount ? ` (${pickedCount})` : "" }}
      </button>

      <button
        type="button"
        class="batch-btn clear"
        :class="{ confirm: confirmingClear }"
        :disabled="busy || !threads.length"
        @click="handleClear"
      >
        {{ confirmingClear ? "确认清空" : "清空全部" }}
      </button>
    </div>

    <input
      v-model="query"
      class="chat-search"
      type="search"
      aria-label="检索对话或消息"
      placeholder="检索对话或消息"
    />

    <div
      v-for="row in threads"
      :key="row.id"
      class="thread-row"
      :class="{
        pick: !managing && active === row.id,
        checked: managing && pickedIds.has(row.id),
      }"
    >
      <label v-if="managing" class="thread-check">
        <input
          type="checkbox"
          :checked="pickedIds.has(row.id)"
          :disabled="busy"
          @change="toggleOne(row.id)"
        />
        <span class="thread-text">
          <b>{{ roleLabel(row.summary || row.name) }}</b>
          <small>
            {{ row.name }} · {{ chatStatus(row.status) }}<template v-if="row.updated"> · {{ ago(row.updated) }}</template>
          </small>
        </span>
      </label>

      <template v-else>
        <button
          class="thread-item"
          type="button"
          :title="row.summary || row.name"
          @click="emit('select', row.id)"
        >
          <b>{{ roleLabel(row.summary || row.name) }}</b>
          <small>
            {{ row.name }} · {{ chatStatus(row.status) }}<template v-if="row.updated"> · {{ ago(row.updated) }}</template>
          </small>
        </button>

        <button
          class="thread-del"
          type="button"
          :disabled="busy"
          title="删除此对话"
          aria-label="删除此对话"
          @click.stop="emit('remove', [row.id])"
        >
          ×
        </button>
      </template>
    </div>

    <p v-if="!threads.length" class="empty">没有匹配的对话</p>
  </aside>
</template>

<style scoped>
.chat-side {
  min-width: 0;
  min-height: 0;
  overflow: auto;
  padding: 16px 12px;
  background: #f8fafc;
  border-right: 1px solid var(--kyen-divider);
}

.side-top {
  display: flex;
  gap: 8px;
  margin-bottom: 10px;
}

.new-chat {
  flex: 1;
  border: 0;
  border-radius: 10px;
  background: var(--kyen-ink);
  color: white;
  padding: 10px 12px;
  cursor: pointer;
}

.manage-btn {
  border: 1px solid var(--kyen-border);
  border-radius: 10px;
  background: white;
  color: var(--kyen-text);
  padding: 0 12px;
  font-size: 13px;
  cursor: pointer;
  white-space: nowrap;
}

.manage-btn.on {
  border-color: var(--kyen-ink);
  color: var(--kyen-ink);
  font-weight: 600;
}

.batch-bar {
  display: flex;
  gap: 6px;
  margin-bottom: 10px;
}

.batch-btn {
  flex: 1;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: white;
  color: var(--kyen-text);
  padding: 6px 4px;
  font-size: 12px;
  cursor: pointer;
  white-space: nowrap;
}

.batch-btn:disabled {
  color: var(--kyen-subtle);
  cursor: default;
}

.batch-btn.danger:not(:disabled) {
  color: #dc2626;
  border-color: #fecaca;
  background: #fef2f2;
}

.batch-btn.clear:not(:disabled) {
  color: var(--kyen-text);
}

.batch-btn.clear.confirm:not(:disabled) {
  color: white;
  background: #dc2626;
  border-color: #dc2626;
}

.chat-search {
  width: 100%;
  border: 1px solid #e5e7eb;
  border-radius: 10px;
  padding: 8px 10px;
  margin-bottom: 12px;
  background: white;
}

.thread-row {
  position: relative;
  display: flex;
  align-items: center;
  border-radius: 10px;
  margin-bottom: 4px;
}

.thread-row:hover {
  background: #eef2f7;
}

.thread-row.pick {
  background: white;
  box-shadow: inset 0 0 0 1px var(--kyen-border);
}

.thread-row.checked {
  background: var(--kyen-tint);
  box-shadow: inset 0 0 0 1px #bfdbfe;
}

.thread-item {
  flex: 1;
  min-width: 0;
  display: block;
  text-align: left;
  border: 0;
  background: transparent;
  padding: 10px 28px 10px 10px;
  cursor: pointer;
}

.thread-check {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px;
  cursor: pointer;
}

.thread-check input {
  flex: none;
  margin: 0;
}

.thread-text {
  min-width: 0;
  flex: 1;
}

.thread-item b,
.thread-item small,
.thread-text b,
.thread-text small {
  display: block;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.thread-item b,
.thread-text b {
  font-weight: 600;
}

.thread-item small,
.thread-text small {
  color: var(--kyen-muted);
  font-size: 12px;
  margin-top: 4px;
}

.thread-del {
  position: absolute;
  right: 6px;
  top: 50%;
  transform: translateY(-50%);
  width: 22px;
  height: 22px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--kyen-subtle);
  font-size: 16px;
  line-height: 1;
  cursor: pointer;
  opacity: 0;
  transition: opacity 0.15s, color 0.15s, background-color 0.15s;
}

.thread-row:hover .thread-del,
.thread-row:focus-within .thread-del {
  opacity: 1;
}

.thread-del:hover:not(:disabled) {
  background: #fee2e2;
  color: #dc2626;
}

.empty {
  color: var(--kyen-muted);
  font-size: 12px;
}

@media (hover: none) {
  .thread-del {
    opacity: 1;
  }
}

@media (max-width: 860px) {
  .chat-side {
    display: none;
    position: absolute;
    inset: 0 auto 0 0;
    width: min(280px, 86vw);
    z-index: 4;
    box-shadow: 8px 0 24px #0f172a14;
  }

  .chat-side.open {
    display: block;
  }
}
</style>
