<script setup lang="ts">
import type { VectorConfig, VectorStore } from '../../api/knowledgeBases'
const store = defineModel<VectorStore>('store', { required: true })
const config = defineModel<VectorConfig>('config', { required: true })
defineProps<{ configured: boolean; disabled?: boolean }>()
</script>

<template>
  <div class="vector-settings">
    <el-form-item label="向量存储">
      <el-select v-model="store" :disabled="disabled">
        <el-option label="PostgreSQL · 本地向量" value="postgres" />
        <el-option label="Milvus · 向量数据库" value="milvus" :disabled="!configured" />
      </el-select>
    </el-form-item>
    <small v-if="!configured">Milvus 服务地址需在服务端配置 KB_MILVUS_URI。</small>
    <template v-if="store === 'milvus'">
      <el-form-item label="Milvus 数据库">
        <el-input v-model="config.database" :disabled="disabled" maxlength="63" />
      </el-form-item>
      <el-form-item label="索引类型">
        <el-select v-model="config.index_type" :disabled="disabled">
          <el-option label="HNSW" value="HNSW" />
          <el-option label="AUTOINDEX" value="AUTOINDEX" />
        </el-select>
      </el-form-item>
      <div v-if="config.index_type === 'HNSW'" class="numbers">
        <label>M <el-input-number v-model="config.m" :min="4" :max="64" :disabled="disabled" /></label>
        <label>建索引 efConstruction <el-input-number v-model="config.ef_construction" :min="8" :max="2048" :disabled="disabled" /></label>
        <label>检索 ef <el-input-number v-model="config.ef" :min="1" :max="2048" :disabled="disabled" /></label>
      </div>
      <small>相似度使用 COSINE。向量维度由所选 Embedding 模型实际输出决定。</small>
    </template>
  </div>
</template>

<style scoped>
.vector-settings { display: grid; gap: 4px; width: 100%; }
.numbers, label { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; font-size: 13px; }
small { color: var(--muted); line-height: 1.5; }
.el-input-number { width: 110px; }
</style>
