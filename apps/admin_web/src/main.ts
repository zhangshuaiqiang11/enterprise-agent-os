import { createApp } from 'vue'

import { createPinia } from 'pinia'

import ElementPlus from 'element-plus'

import 'element-plus/dist/index.css'

import './assets/main.css'
import './assets/theme.css'

import App from './App.vue'

import router from './router'

import { useAuthStore } from './stores/auth'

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