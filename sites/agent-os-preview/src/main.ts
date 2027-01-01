import { createApp } from 'vue'
import { installDemoChat } from './demoApi'
import { setAccessToken } from './api/http'

import { createPinia } from 'pinia'

import ElementPlus from 'element-plus'

import 'element-plus/dist/index.css'

import './assets/main.css'
import './assets/theme.css'

import App from './App.vue'

import router from './router'

import { useAuthStore } from './stores/auth'

installDemoChat()
setAccessToken('demo-session')
const notice = document.createElement('div')
notice.textContent = '演示环境 · 合成数据 · 未连接真实服务'
notice.setAttribute('role', 'note')
notice.style.cssText = 'position:fixed;bottom:8px;right:12px;z-index:9999;background:#162b45;color:#fff;border-radius:20px;padding:6px 12px;font:12px system-ui;pointer-events:none;box-shadow:0 2px 8px #0002'
document.body.appendChild(notice)

const app = createApp(App)

const pinia = createPinia()

app.use(pinia)
app.use(router)
app.use(ElementPlus)

window.addEventListener(
  'auth-expired',
  () => {
    const auth = useAuthStore(pinia)

    auth.logout()

    void router.replace('/login')
  },
)

app.mount('#app')