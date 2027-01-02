import axios from 'axios'

import { ElMessage } from 'element-plus'

const TOKEN_KEY = 'admin_access_token'

function readStoredToken() {
  return localStorage.getItem(TOKEN_KEY) ?? ''
}

let accessToken = readStoredToken()

export function getAccessToken() {
  return accessToken
}

export function setAccessToken(token: string) {
  accessToken = token

  if (token) {
    localStorage.setItem(TOKEN_KEY, token)
  } else {
    localStorage.removeItem(TOKEN_KEY)
  }
}

const http = axios.create({
  baseURL: '/api/v1',

  timeout: 70000,

  headers: {
    'Content-Type': 'application/json',
  },
})

http.interceptors.request.use((config) => {
  if (accessToken) {
    config.headers.Authorization =
      `Bearer ${accessToken}`
  }

  // 上传 FormData 时必须移除默认的 application/json，让浏览器自动生成 multipart boundary
  if (config.data instanceof FormData) {
    delete config.headers['Content-Type']
  }

  return config
})

http.interceptors.response.use(
  (response) => {
    const requestId =
      response.headers['x-request-id']

    const elapsed =
      response.headers['x-process-time-ms']

    if (import.meta.env.DEV) {
      console.info('[Agent API]', {
        url: response.config.url,
        status: response.status,
        requestId,
        elapsed,
      })
    }

    return response
  },

  (error) => {
    const status = error.response?.status

    const requestId =
      error.response?.headers?.['x-request-id']

    const detail =
      error.response?.data?.detail

    const isLogin =
      error.config?.url === '/auth/login'

    let message = '请求失败，请稍后重试'

    const followUp = error.config?.url?.endsWith('/follow-ups') ||
      error.config?.url?.endsWith('/plan/preview') || error.config?.url?.endsWith('/studio/plan')
    const isFileApi = Boolean(error.config?.url?.startsWith('/files'))
    const isDataApi = /^\/(knowledge|data-sources)(\/|$)/.test(error.config?.url ?? '')
    const isIamApi = Boolean(error.config?.url?.startsWith('/iam'))
    const isSandboxApi = Boolean(error.config?.url?.startsWith('/sandboxes'))
    const isQuotaApi = Boolean(error.config?.url?.startsWith('/quotas'))
    if (status === 503 && error.response?.data?.code === 'DB_UNAVAILABLE') {
      message = '数据库暂不可用，请稍后重试或联系管理员。'
    } else if (isDataApi && error.config?.url?.endsWith('/ask-sql') && status === 503 && typeof detail === 'string') {
      message = detail
    } else if (followUp && (status === 409 || status === 422) && typeof detail === 'string') {
      message = detail
    } else if ((isFileApi || isIamApi || isDataApi || isSandboxApi || isQuotaApi) && [400, 403, 404, 409, 410, 413, 415, 422, 429, 502, 503, 504].includes(status ?? 0) && typeof detail === 'string') {
      message = detail
    } else if (status === 401) {
      if (isLogin) {
        message = '账号或密码错误'
      } else {
        message = '登录已过期，请重新登录'

        setAccessToken('')

        window.dispatchEvent(
          new Event('auth-expired'),
        )
      }
    } else if (
      [403, 404, 422].includes(status ?? 0) &&
      typeof detail === 'string' &&
      /[\u4e00-\u9fff]/.test(detail)
    ) {
      message = detail
    } else if (status === 403) {
      message = '当前账号没有操作权限'
    } else if (status === 404) {
      message = '资源不存在或不可访问'
    } else if (status === 409) {
      message = '任务状态已变化，请刷新'
    } else if (status === 422) {
      message = '请求参数不正确'
    } else if (status === 502) {
      message = '这次 Agent 调用没有成功，请检查输入后再试'
    } else if (status === 503) {
      message = 'Agent 暂时不可用'
    } else if (status === 504) {
      message = 'Agent 执行超时'
    } else if (error.code === 'ECONNABORTED') {
      message = '请求超时，请先检查任务状态'
    } else if (!error.response) {
      message = '无法连接后台服务'
    } else if (typeof detail === 'string') {
      message = detail
    }

    if (requestId) {
      message += `（请求编号 ${requestId}）`
    }

    ElMessage.error(message)

    return Promise.reject(Object.assign(new Error(message), { status }))
  },
)

export default http
