<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";

import type { ChatMessage, ChatStep, Evidence } from "../../types/studio";
import { renderMarkdownSafe } from "../../utils/markdown";
import { stepDuration } from "../../utils/chatProgress";

const props = defineProps<{
  messages: ChatMessage[];
  total: number;
  thinking: boolean;
  steps: ChatStep[];
  runId?: string;
  rev?: number;
  canAudit: boolean;
  isPlan?: boolean;
  emptyHint?: string;
}>();

const emit = defineEmits<{
  jump: [];
  path: [evidence: Evidence];
  audit: [];
}>();

const stepText: Record<ChatStep["state"], string> = {
  done: "完成",
  active: "进行中",
  failed: "失败",
  skipped: "已跳过",
  waiting: "等待",
  partial: "部分完成",
  denied: "已拒绝",
  cancelled: "已取消",
  unknown: "状态未知",
};

const stream = ref<HTMLElement>();
const now = ref(Date.now());
const hasActiveStep = computed(() => props.steps.some(step => step.state === "active") ||
  props.messages.some(message => message.live && message.steps?.some(step => step.state === "active")));
let clock: ReturnType<typeof setInterval> | undefined;
watch(hasActiveStep, active => {
  if (clock) clearInterval(clock);
  clock = undefined;
  if (active) {
    now.value = Date.now();
    clock = setInterval(() => { now.value = Date.now(); }, 250);
  }
}, { immediate: true });
onUnmounted(() => { if (clock) clearInterval(clock); });

let stick = true;

function onScroll() {
  const box = stream.value;

  if (box) {
    stick = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
  }
}

async function toBottom() {
  await nextTick();

  const box = stream.value;

  if (box) {
    box.scrollTop = box.scrollHeight;
  }
}

function follow() {
  stick = true;

  void toBottom();
}

watch(
  () => [
    props.messages.length,
    props.messages.at(-1)?.body,
    props.thinking,
    props.steps.map(step => step.id + ":" + step.state).join("|"),
  ],
  () => {
    if (stick) {
      void toBottom();
    }
  }
);

watch(() => props.runId, follow);

onMounted(follow);

defineExpose({ follow });
</script>

<template>
  <div class="chat-main">
    <details v-if="runId" class="chat-more">
      <summary>更多</summary>

      <div class="chat-more-body">
        <small>运行编号</small>
        <code>{{ runId }}</code>
        <button type="button" @click="emit('jump')">最新事件 #{{ rev }} ↗</button>
        <button v-if="canAudit" type="button" @click="emit('audit')">
          查看上下文与 Token ↗
        </button>
      </div>
    </details>

    <div ref="stream" class="chat-stream" @scroll.passive="onScroll">
      <div v-if="!total && !thinking" class="chat-empty">
        <b>开始对话</b>
        <template v-if="isPlan">
          <p>可以直接输入任何问题，例如「在吗」「帮我统计第三集分镜和配音附件」</p>
          <p>系统会先识别意图并保留原文；如涉及入职规划（如「流程入职，只要账号」）再进入规划确认</p>
        </template>
        <p v-else>{{ emptyHint || "直接输入你的问题或业务编号。需要确认时，在下方回复即可。" }}</p>
      </div>

      <div v-else-if="total && !messages.length" class="chat-empty">
        <b>没有匹配的消息</b>
        <p>换一个检索词，或清空检索后继续查看完整对话。</p>
      </div>

      <article
        v-for="item in messages"
        :key="item.role + item.id"
        :id="item.evidence ? 'reply-' + item.evidence.message : undefined"
        class="chat-row"
        :class="item.role"
      >
        <span class="chat-avatar" aria-hidden="true">
          {{ item.role === "user" ? "你" : "助" }}
        </span>

        <div class="chat-bubble">
          <header>
            <b v-if="item.role === 'assistant' && item.title !== '助手'">{{ item.title }}</b>
            <small>{{ item.time }}</small>
          </header>

          <div
            v-if="item.role === 'assistant'"
            class="markdown-body"
            v-html="renderMarkdownSafe(item.body)"
          ></div>
          <p v-else>{{ item.body }}</p>

          <RouterLink
            v-if="item.analysisRunId"
            class="source-link"
            :to="{ path: '/studio/quote-analysis', query: { run: item.analysisRunId } }"
          >查看报价分析进度与报告 ↗</RouterLink>
          <button
            v-if="item.evidence"
            class="source-link"
            type="button"
            @click="emit('path', item.evidence)"
          >
            {{ item.title === '本次记录' ? '查看引用依据' : '本轮执行路径' }}
            #{{ item.evidence.start }}<template v-if="item.evidence.start !== item.evidence.end">–{{ item.evidence.end }}</template> ↗
          </button>
          <details v-if="item.steps?.length" class="chat-steps" :open="item.live || undefined">
            <summary>处理过程 · {{ item.steps.length }} 步</summary>

            <ol>
              <li v-for="step in item.steps" :key="step.id || step.label" :data-state="step.state"
                :style="{ marginLeft: (step.depth || 0) * 12 + 'px' }">
                {{ step.label }}
                <small>{{ stepText[step.state] }}</small>
                <time v-if="stepDuration(step, now)" aria-live="off">{{ stepDuration(step, now) }}</time>
              </li>
            </ol>
          </details>
        </div>
      </article>

      <article v-if="thinking" class="chat-row assistant">
        <span class="chat-avatar" aria-hidden="true">助</span>

        <div class="chat-bubble thinking" role="status">
          <p class="thinking-head">
            {{ steps.length ? "正在处理" : "正在思考" }}
            <span class="dots" aria-hidden="true"><i></i><i></i><i></i></span>
          </p>

          <ol v-if="steps.length" class="chat-steps-live">
            <li v-for="step in steps" :key="step.id || step.label" :data-state="step.state"
              :style="{ marginLeft: (step.depth || 0) * 12 + 'px' }">
              {{ step.label }}
              <small>{{ stepText[step.state] }}</small>
              <time v-if="stepDuration(step, now)" aria-live="off">{{ stepDuration(step, now) }}</time>
            </li>
          </ol>
        </div>
      </article>
    </div>
  </div>
</template>

<style scoped>
.source-link {
  display: block; margin-top: 10px; padding: 5px 9px;
  color: #135f59; background: #edf8f5; border: 1px solid #c5e5dc;
  border-radius: 7px; font-size: 12px; cursor: pointer;
}
.source-link:hover { background: #daf2eb; }
.chat-row:focus-within .chat-bubble { outline: 2px solid #b2dcd6; }

.chat-main {
  position: relative;
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.chat-more {
  position: absolute;
  top: 10px;
  right: 16px;
  z-index: 2;
  font-size: 12px;
}

.chat-more summary {
  list-style: none;
  cursor: pointer;
  color: #64748b;
  background: white;
  border: 1px solid #e5e7eb;
  border-radius: 999px;
  padding: 4px 12px;
}

.chat-more summary::-webkit-details-marker {
  display: none;
}

.chat-more[open] summary {
  color: #111827;
  border-color: #cbd5e1;
}

.chat-more-body {
  position: absolute;
  right: 0;
  margin-top: 6px;
  width: 280px;
  display: grid;
  gap: 6px;
  padding: 12px;
  background: white;
  border: 1px solid #e5e7eb;
  border-radius: 12px;
  box-shadow: 0 8px 30px #0f172a14;
}

.chat-more-body small {
  color: #94a3b8;
}

.chat-more-body code {
  user-select: all;
  overflow-wrap: anywhere;
  color: #334155;
}

.chat-more-body button {
  text-align: left;
  border: 0;
  border-radius: 8px;
  padding: 6px 8px;
  background: #f8fafc;
  color: #1d4ed8;
  cursor: pointer;
}

.chat-more-body button:hover {
  background: #eff6ff;
}

.chat-stream {
  flex: 1;
  overflow: auto;
  padding: 28px 18% 12px;
}

.chat-empty {
  max-width: 460px;
  margin: 12vh auto 0;
  text-align: center;
}

.chat-empty b {
  display: block;
  margin-bottom: 8px;
  font-size: 28px;
}

.chat-empty p {
  color: #64748b;
  line-height: 1.7;
}

.chat-row {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  margin: 0 0 18px;
}

.chat-row.user {
  flex-direction: row-reverse;
}

.chat-avatar {
  flex: none;
  width: 28px;
  height: 28px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  background: #111827;
  color: white;
  font-size: 12px;
}

.chat-row.user .chat-avatar {
  background: #e5e7eb;
  color: #111827;
}

.chat-bubble {
  max-width: min(680px, 100%);
  color: #111827;
  background: white;
  border: 1px solid #e6eaf0;
  border-radius: 18px;
  padding: 10px 14px;
}

.chat-row.user .chat-bubble {
  background: #f3f4f6;
  border-color: transparent;
}

.chat-bubble header {
  display: flex;
  gap: 8px;
  align-items: baseline;
  margin-bottom: 4px;
}

.chat-row.user .chat-bubble header {
  justify-content: flex-end;
}

.chat-bubble small {
  color: #94a3b8;
  font-size: 12px;
}

.chat-bubble p {
  margin: 0;
  line-height: 1.7;
  white-space: pre-wrap;
}

.markdown-body {
  line-height: 1.7;
  overflow-wrap: anywhere;
  min-width: 0;
}

.markdown-body :deep(p) {
  margin: 0 0 0.65em;
  white-space: normal;
}

.markdown-body :deep(h1),
.markdown-body :deep(h2),
.markdown-body :deep(h3),
.markdown-body :deep(h4) {
  margin: 0.8em 0 0.4em;
  line-height: 1.35;
}

.markdown-body :deep(ul),
.markdown-body :deep(ol) {
  margin: 0.4em 0 0.65em;
  padding-left: 1.6em;
}

.markdown-body :deep(pre) {
  overflow-x: auto;
  padding: 10px 12px;
  background: #f3f4f6;
  border-radius: 8px;
  white-space: pre;
  overflow-wrap: normal;
}

.markdown-body :deep(code) {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  background: #f3f4f6;
  border-radius: 4px;
  padding: 0.1em 0.25em;
}

.markdown-body :deep(pre code) { padding: 0; }
.markdown-body :deep(blockquote) {
  margin: 0.6em 0;
  padding-left: 0.8em;
  border-left: 3px solid #cbd5e1;
  color: #475569;
}
.markdown-body :deep(table) {
  display: block;
  max-width: 100%;
  overflow-x: auto;
  border-collapse: collapse;
}
.markdown-body :deep(th),
.markdown-body :deep(td) {
  padding: 5px 9px;
  border: 1px solid #dbe2ea;
}
.markdown-body :deep(a) { color: #1d4ed8; text-decoration: underline; }
.markdown-body > :deep(:first-child) { margin-top: 0; }
.markdown-body > :deep(:last-child) { margin-bottom: 0; }

.chat-steps {
  margin-top: 8px;
}

.chat-steps summary {
  cursor: pointer;
  color: #64748b;
  font-size: 12px;
}

.chat-steps ol,
.chat-steps-live {
  margin: 8px 0 0;
  padding-left: 20px;
  font-size: 13px;
  color: #475569;
  line-height: 1.8;
}

.chat-steps li small,
.chat-steps-live li small {
  margin-left: 6px;
}

.chat-steps time,
.chat-steps-live time {
  margin-left: 8px;
  color: #64748b;
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}

li[data-state="active"] small {
  color: #2563eb;
}

li[data-state="failed"] small {
  color: #dc2626;
}

.thinking {
  color: #64748b;
}

.thinking-head {
  display: flex;
  align-items: center;
  gap: 8px;
}

.dots {
  display: inline-flex;
  gap: 4px;
}

.dots i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #94a3b8;
  animation: blink 1.2s ease-in-out infinite;
}

.dots i:nth-child(2) {
  animation-delay: 0.2s;
}

.dots i:nth-child(3) {
  animation-delay: 0.4s;
}

@keyframes blink {
  0%,
  80%,
  100% {
    opacity: 0.25;
  }

  40% {
    opacity: 1;
  }
}

@media (prefers-reduced-motion: reduce) {
  .dots i {
    animation: none;
    opacity: 0.6;
  }
}

@media (max-width: 1100px) {
  .chat-stream {
    padding-left: 8%;
    padding-right: 8%;
  }
}

@media (max-width: 860px) {
  .chat-stream {
    padding-left: 12px;
    padding-right: 12px;
  }
}
</style>
