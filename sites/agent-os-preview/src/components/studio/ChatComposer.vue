<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import { chatShortcuts, type ChatShortcut, type ShortcutResource } from "../../utils/chatShortcuts";

import type { InterruptOption, Row } from "../../types/studio";

const props = defineProps<{
  choices: InterruptOption[];
  threads?: Row[];
  active?: string;
  permissions?: string[];
  resources?: ShortcutResource[];
  busy: boolean;
  notice?: string;
  placeholder?: string;
}>();

const emit = defineEmits<{
  submit: [];
  discover: [];
  history: [id: string];
  catalog: [path: string];
  pick: [option: InterruptOption];
}>();

const draft = defineModel<string>({ required: true });

const form = ref<HTMLFormElement>();

const input = ref<HTMLTextAreaElement>();

const focused = ref(false);
const dismissed = ref(false);
const selected = ref(0);
const inlineCatalog = ref<"agent"|"connector"|"skill"|null>(null);
const catalogSearch = ref("");
const inlineRows = computed(()=>(props.resources || []).filter(r=>r.kind===inlineCatalog.value &&
  (r.name+" "+r.id).toLowerCase().includes(catalogSearch.value.toLowerCase().trim())));
const supportsShortcuts = computed(() => !!props.threads && !props.choices.length && !props.notice);
const reference = /^@(?:connector:[a-f0-9]{32}|skill:[a-f0-9]{32}|agent:asset-[a-f0-9]{32}|kb:[a-f0-9]{32}|history:[a-f0-9]{32}(?:#\d+)?|tool:public_(?:web|repository|encyclopedia)_search|skill:quote-brief)(?:\s|$)/;
const selecting = computed(() => supportsShortcuts.value && !props.busy &&
  !dismissed.value && !reference.test(draft.value) && /^@[^@\n]*$/.test(draft.value));
const menu = computed(() => focused.value && selecting.value);
const incomplete = computed(() => supportsShortcuts.value &&
  (/^(查询审批单 review-|查询报价 quote-|@skill:quote-brief quote-)$/.test(draft.value.trim()) ||
    (/^@(agent|kb|tool|skill):/.test(draft.value) && reference.test(draft.value) && !draft.value.trim().includes(" "))));

const blocked = computed(() => selecting.value || incomplete.value || !!props.notice || props.busy || !draft.value.trim());
const items = computed(() => menu.value
  ? chatShortcuts(draft.value.slice(1), props.threads ?? [], props.active ?? "", props.permissions ?? [], props.resources ?? [])
  : []);
watch(draft, () => { dismissed.value = false; selected.value = 0; });
watch(items, () => { selected.value = 0; });
watch(menu, open => { if(open) emit("discover"); });

function choose(item: ChatShortcut) {
  if (!menu.value || !items.value.includes(item)) return;
  if (item.kind === "query") {
    draft.value = item.draft;
    void nextTick(focus);
    return;
  }
  draft.value = "";
  if (item.kind === "history") emit("history", item.id);
  else {
    inlineCatalog.value = item.path==="/catalog/agents" ? "agent" : item.path==="/catalog/mcp" ? "connector" : "skill";
    catalogSearch.value="";
    emit("discover");
  }
}

function chooseResource(row: ShortcutResource) {
  if (row.kind==="kb") return;
  draft.value = row.kind==="connector" ? "@connector:"+row.id+" {}" :
    row.kind==="skill" && row.id==="quote-brief" ? "@skill:quote-brief quote-" : "@"+row.kind+":"+row.id+" ";
  inlineCatalog.value=null;
  void nextTick(focus);
}

function choiceLetter(index: number) {
  return String.fromCharCode(65 + index);
}

function focus() {
  input.value?.focus();
}

function send() {
  if (blocked.value) {
    return;
  }

  emit("submit");
}

function onKeydown(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229) return;
  if (menu.value) {
    if (event.key === "Escape") {
      event.preventDefault();
      dismissed.value = true;
      return;
    }
    const count = items.value.length;
    if (count && (event.key === "ArrowDown" || event.key === "ArrowUp")) {
      event.preventDefault();
      selected.value = (selected.value + (event.key === "ArrowDown" ? 1 : -1) + count) % count;
      void nextTick(() => document.getElementById("shortcut-" + selected.value)?.scrollIntoView?.({ block: "nearest" }));
      return;
    }
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      const item = items.value[selected.value];
      if (item) choose(item);
      return;
    }
  }
  if (event.key !== "Enter" || event.shiftKey) {
    return;
  }

  event.preventDefault();

  if (blocked.value) {
    return;
  }

  form.value?.requestSubmit();
}

defineExpose({ focus });
</script>

<template>
  <div class="composer-wrap" :class="{ asking: choices.length }">
    <div v-if="choices.length" class="chat-choices">
      <button
        v-for="(option, index) in choices"
        :key="option.value"
        class="ask-option"
        type="button"
        :disabled="busy"
        @click="emit('pick', option)"
      >
        <span class="choice-key">{{ choiceLetter(index) }}</span>
        {{ option.label }}
      </button>
      <button
        v-if="!notice"
        class="ask-option custom"
        type="button"
        :disabled="busy"
        @click="focus"
      >
        <span class="choice-key">{{ choiceLetter(choices.length) }}</span>
        自己输入
      </button>
    </div>

    <p v-if="notice" class="choice-note" role="status">{{ notice }}</p>
    <form v-else ref="form" class="composer" @submit.prevent="send">
      <div v-if="inlineCatalog" class="inline-catalog">
        <div class="inline-head"><b>{{inlineCatalog==='agent'?'Agent':inlineCatalog==='connector'?'MCP':'Skill'}} 目录</b>
          <button type="button" @click="inlineCatalog=null">关闭</button></div>
        <input v-model="catalogSearch" placeholder="搜索当前可用能力" />
        <button v-for="row in inlineRows" :key="row.id" type="button" class="inline-row" @click="chooseResource(row)">
          <span>{{row.name}}</span><small>选择</small>
        </button>
        <p v-if="!inlineRows.length">暂无匹配的已授权能力</p>
      </div>
      <label class="visually-hidden" for="studio-chat-input">消息</label>
      <div v-if="menu" id="chat-shortcuts" class="shortcuts" role="listbox" aria-label="快捷操作">
        <button v-for="(item, index) in items" :id="'shortcut-' + index" :key="index"
          type="button" role="option" tabindex="-1" :aria-selected="selected === index"
          @mousedown.prevent @click="choose(item)">
          <span>{{ item.title }}</span><small>{{ item.hint }}</small>
        </button>
        <p v-if="!items.length">没有匹配的会话或操作，Esc 关闭</p>
      </div>
      <small v-if="incomplete" class="id-hint" role="status">请补全任务或编号后发送</small>
      <textarea
        id="studio-chat-input"
        ref="input"
        v-model="draft"
        rows="1"
        enterkeyhint="send"
        :placeholder="choices.length ? '直接回复，或先选上面的选项' : (placeholder || '给 Studio 发消息，/team 自动组队，/task 编排只读任务')"
        :aria-controls="menu ? 'chat-shortcuts' : undefined"
        :aria-activedescendant="items.length ? 'shortcut-' + selected : undefined"
        @focus="focused = true"
        @blur="focused = false"
        @keydown="onKeydown"
      />

      <button
        class="send"
        type="submit"
        :aria-label="busy ? '正在发送' : '发送'"
        :title="incomplete ? '请填写完整单号' : selecting ? '选择快捷操作，或按 Esc 退出' : busy ? '正在处理上一条消息，请稍候' : !draft.trim() ? '请输入消息内容' : '发送（Enter）'"
        :disabled="blocked"
      >
        ↑
      </button>
    </form>
  </div>
</template>

<style scoped>
.composer-wrap {
  position: relative;
  margin: 0 18% 18px;
}

.id-hint {
  position: absolute;
  bottom: calc(100% + 4px);
  padding: 4px 8px;
  background: var(--kyen-tint);
  border-radius: 6px;
  color: var(--kyen-brand-deep);
}
.shortcuts {
  position: absolute;
  z-index: 5;
  inset: auto 0 calc(100% + 6px);
  max-height: min(35vh, 280px);
  overflow: auto;
  padding: 6px;
  border-radius: 14px;
  border: 1px solid #dbe3ed;
  background: white;
  box-shadow: 0 8px 28px #0f172a14;
}
.shortcuts button {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 10px 12px;
  background: transparent;
  border: 0;
  border-radius: 8px;
  cursor: pointer;
  text-align: left;
  font: inherit;
  color: var(--kyen-ink);
}
.shortcuts button[aria-selected="true"], .shortcuts button:hover { background: var(--kyen-tint); color: var(--kyen-brand-deep); }
.shortcuts span { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.shortcuts small, .shortcuts p { color: var(--kyen-muted); flex: none; font-size: 12px; }
.shortcuts p { padding: 6px 10px; margin: 0; }
.choice-note {
  margin: 0;
  padding: 10px 16px;
  color: var(--kyen-text);
  background: #f1f5f9;
  font-size: 13px;
  line-height: 1.6;
}

.composer-wrap.asking {
  background: white;
  border: 1px solid #e5e7eb;
  border-radius: 20px;
  box-shadow: 0 8px 30px #0f172a0d;
  overflow: hidden;
}

.chat-choices {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px;
  border-bottom: 1px solid #f1f5f9;
}

.ask-option {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  border: 0;
  background: transparent;
  color: var(--kyen-ink);
  border-radius: 10px;
  padding: 8px;
  text-align: left;
  cursor: pointer;
  font: inherit;
  font-size: 14px;
  line-height: 1.4;
}

.ask-option:hover:not(:disabled) {
  background: #f8fafc;
}

.ask-option:disabled {
  cursor: default;
  color: var(--kyen-subtle);
}

.choice-key {
  width: 22px;
  height: 22px;
  border-radius: 6px;
  background: var(--kyen-tint);
  color: var(--kyen-brand-deep);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: 600;
  flex: none;
}

.ask-option.custom .choice-key {
  background: #f1f5f9;
  color: var(--kyen-text);
}

.composer {
  display: flex;
  gap: 10px;
  align-items: flex-end;
  margin: 0;
  padding: 10px 10px 10px 16px;
  background: white;
  border: 1px solid #e5e7eb;
  border-radius: 16px;
  box-shadow: 0 8px 30px #0f172a0d;
}

.composer-wrap.asking .composer {
  border: 0;
  border-radius: 0;
  box-shadow: none;
}

.composer textarea {
  flex: 1;
  min-width: 0;
  field-sizing: content;
  border: 0;
  resize: none;
  min-height: 40px;
  max-height: 160px;
  min-block-size: calc(1lh + 16px);
  max-block-size: calc(6lh + 16px);
  padding: 8px 0;
  outline: none;
  font: inherit;
  font-size: 15px;
  line-height: 1.5;
  background: transparent;
}

.send {
  flex: none;
  width: 34px;
  height: 34px;
  border: 0;
  border-radius: 50%;
  background: var(--kyen-brand);
  color: white;
  cursor: pointer;
}

.send:disabled {
  background: #e5e7eb;
  color: var(--kyen-subtle);
  cursor: default;
}

.visually-hidden {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}

@media (max-width: 1100px) {
  .composer-wrap {
    margin-left: 8%;
    margin-right: 8%;
  }
}

@media (max-width: 860px) {
  .composer-wrap {
    margin-left: 12px;
    margin-right: 12px;
  }
}
</style>

<style scoped>
.inline-catalog { display:flex; flex-direction:column; gap:6px; padding:12px; border:1px solid var(--kyen-border); border-radius:12px; background:var(--kyen-surface,white); margin-bottom:10px; max-height:280px; overflow:auto; }
.inline-head,.inline-row { display:flex; justify-content:space-between; align-items:center; gap:12px; }
.inline-catalog button { cursor:pointer; color:var(--kyen-brand-deep); background:transparent; border:0; padding:5px; text-align:left; }
.inline-catalog input { border:1px solid var(--kyen-border); border-radius:6px; padding:6px; }
.inline-row:hover { background:var(--kyen-tint); }
</style>
