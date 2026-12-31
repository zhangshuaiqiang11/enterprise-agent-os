<script setup lang="ts">
import { ref } from "vue";

import type { InterruptOption } from "../../types/studio";

const props = defineProps<{
  choices: InterruptOption[];
  busy: boolean;
  notice?: string;
  placeholder?: string;
}>();

const emit = defineEmits<{
  submit: [];
  pick: [option: InterruptOption];
}>();

const draft = defineModel<string>({ required: true });

const form = ref<HTMLFormElement>();

const input = ref<HTMLTextAreaElement>();

function choiceLetter(index: number) {
  return String.fromCharCode(65 + index);
}

function focus() {
  input.value?.focus();
}

function send() {
  if (props.notice || props.busy || !draft.value.trim()) {
    return;
  }

  emit("submit");
}

function onKeydown(event: KeyboardEvent) {
  if (event.key !== "Enter" || event.shiftKey) {
    return;
  }

  event.preventDefault();

  if (event.isComposing || event.keyCode === 229) {
    return;
  }

  if (props.notice || props.busy || !draft.value.trim()) {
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
      <label class="visually-hidden" for="studio-chat-input">消息</label>
      <textarea
        id="studio-chat-input"
        ref="input"
        v-model="draft"
        rows="1"
        enterkeyhint="send"
        :placeholder="choices.length ? '直接回复，或先选上面的选项' : (placeholder || '给 Studio 发消息，Shift+Enter 换行')"
        @keydown="onKeydown"
      />

      <button
        class="send"
        type="submit"
        :aria-label="busy ? '正在发送' : '发送'"
        :title="busy ? '正在处理上一条消息，请稍候' : !draft.trim() ? '请输入消息内容' : '发送（Enter）'"
        :disabled="busy || !draft.trim()"
      >
        ↑
      </button>
    </form>
  </div>
</template>

<style scoped>
.composer-wrap {
  margin: 0 18% 18px;
}

.choice-note {
  margin: 0;
  padding: 10px 16px;
  color: #475569;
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
  color: #111827;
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
  color: #94a3b8;
}

.choice-key {
  width: 22px;
  height: 22px;
  border-radius: 6px;
  background: #eff6ff;
  color: #1d4ed8;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: 600;
  flex: none;
}

.ask-option.custom .choice-key {
  background: #f1f5f9;
  color: #475569;
}

.composer {
  display: flex;
  gap: 10px;
  align-items: flex-end;
  margin: 0;
  padding: 10px 10px 10px 16px;
  background: white;
  border: 1px solid #e5e7eb;
  border-radius: 24px;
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
  background: #111827;
  color: white;
  cursor: pointer;
}

.send:disabled {
  background: #e5e7eb;
  color: #94a3b8;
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
