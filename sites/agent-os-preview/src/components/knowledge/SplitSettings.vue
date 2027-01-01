<script setup lang="ts">
import { computed } from 'vue'
import type { Split, SplitStrategy } from '../../api/knowledgeBases'
import { strategyNames } from './format'

const settings = defineModel<Split>({ required: true })
const methods: SplitStrategy[] = ['parent_child', 'semantic', 'sentence', 'rule', 'fixed_token']
const descriptions: Record<SplitStrategy, string> = {
  parent_child: '推荐。以句子组成小块检索，并保留同页父块供回答模型参考。',
  semantic: '比较相邻句子的向量相似度，在话题变化处切分。建库会增加模型调用。',
  sentence: '按句子切分，过长句子按字数兜底。适合短文本。',
  rule: '按换行划分记录并合并短行。适合逐行记录和表格文本。',
  fixed_token: '按 cl100k_base Token 数切分，需预先缓存分词词表。',
  structure: '历史版本按 Markdown 标题分段，重建时可选择新策略。',
  fixed: '历史版本按字符定长切分，重建时可选择新策略。',
}
const options = computed(() => ['structure', 'fixed'].includes(settings.value.strategy)
  ? [...methods, settings.value.strategy] : methods)
</script>

<template>
  <div class="split-settings">
    <label>切分策略
      <el-select v-model="settings.strategy" aria-label="切分策略">
        <el-option v-for="method in options" :key="method" :value="method" :label="strategyNames[method]"
          :disabled="method === 'structure' || method === 'fixed'" />
      </el-select>
    </label>
    <small>{{ descriptions[settings.strategy] }}</small>
    <div class="numbers">
      <label>{{ settings.strategy === 'fixed_token' ? '每片 Token 上限' : '每片字数上限' }}
        <el-input-number v-model="settings.size" :min="100" :max="1500" :precision="0" :step="50"
          :value-on-clear="500" controls-position="right" />
      </label>
      <label v-if="settings.strategy !== 'sentence'">重叠上限
        <el-input-number v-model="settings.overlap" :min="0" :max="Math.floor(settings.size / 2)" :precision="0"
          :step="10" :value-on-clear="0" controls-position="right" />
      </label>
    </div>
    <small v-if="settings.strategy === 'parent_child'">父块上限为子块的 3 倍，最多 4500 字。完整句子放不下时按长度切分。</small>
  </div>
</template>

<style scoped>
.split-settings { display: grid; gap: 9px; }
label, .numbers { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; font-size: 13px; }
small { color: var(--muted); line-height: 1.5; }
.el-input-number { width: 100px; }
.el-select { width: 180px; }
</style>
