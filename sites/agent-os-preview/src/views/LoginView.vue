<script setup lang="ts">
import BrandMark from "../components/navigation/BrandMark.vue"
import { reactive, ref } from 'vue'

import { useRoute, useRouter } from 'vue-router'

import { ElMessage } from 'element-plus'

import { useAuthStore } from '../stores/auth'

const auth = useAuthStore()

const router = useRouter()

const route = useRoute()

const loading = ref(false)

const form = reactive({
  username: '',
  password: '',
})

async function submit() {
  if (loading.value) return

  if (!form.username || !form.password) {
    ElMessage.warning('请输入账号和密码')
    return
  }

  loading.value = true

  try {
    await auth.login({
      username: form.username.trim(),
      password: form.password,
    })

    const redirect = route.query.redirect

    await router.replace(
      typeof redirect === 'string' &&
        redirect.startsWith('/') &&
        !redirect.startsWith('//')
        ? redirect
        : '/studio',
    )
  } catch {
    form.password = ''
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <main class="login-page">
    <section class="login-card">
      <div class="brand"><BrandMark /></div>

      <h1>企业智能体平台</h1>

      <p>登录你的企业工作空间</p>

      <el-form
        label-position="top"
        @submit.prevent="submit"
      >
        <el-form-item label="账号">
          <el-input
            v-model="form.username"
            placeholder="企业账号"
            size="large"
            autocomplete="username"
          />
        </el-form-item>

        <el-form-item label="密码">
          <el-input
            v-model="form.password"
            type="password"
            placeholder="请输入密码"
            show-password
            size="large"
            autocomplete="current-password"
          />
        </el-form-item>

        <el-button
          type="primary"
          native-type="submit"
          size="large"
          :loading="loading"
          style="width: 100%"
        >
          登录工作空间
        </el-button>
      </el-form>
    </section>
  </main>
</template>

<style scoped>
.login-page {
  min-height: 100vh;
  display: grid;
  place-items: center;

  background:
    radial-gradient(
      circle at 20% 20%,
      #dce9ff,
      transparent 45%
    ),
    #f4f7fc;
}

.login-card {
  width: min(420px, 92vw);
  padding: 38px;
  background: white;
  border: 1px solid var(--kyen-border);
  border-radius: 20px;
  box-shadow: 0 18px 60px #20355d10;
}

.brand {
  color: var(--kyen-brand);
  font-weight: 800;
  letter-spacing: 3px;
  margin-bottom: 28px;
}

h1 {
  font-size: 26px;
  margin-bottom: 10px;
}

p {
  color: var(--kyen-muted);
  margin-bottom: 32px;
}
</style>