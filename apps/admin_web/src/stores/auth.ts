import { studioSession } from "../utils/studioSession";
import { computed, ref } from 'vue'

import { defineStore } from 'pinia'

import {
  loginApi,
  getCurrentUserApi,
} from '../api/auth'

import {
  getAccessToken,
  setAccessToken,
} from '../api/http'

import type {
  UserInfo,
  LoginRequest,
} from '../types'

export const useAuthStore = defineStore(
  'auth',
  () => {
    const user = ref<UserInfo | null>(null)

    const isLoggedIn = computed(
      () => user.value !== null,
    )

    function hasPermission(
      permission: string,
    ): boolean {
      return (
        user.value?.permissions?.includes(
          permission,
        ) ?? false
      )
    }

    const canReview = computed(() =>
      [
        'agent:invoke',
        'review:read',
        'review:approve',
      ].every(hasPermission),
    )

    const canManageIam = computed(() => hasPermission('iam:manage'))
    const canSandbox = computed(() => hasPermission('sandbox:read') || hasPermission('sandbox:admin'))

    let restorePromise: Promise<void> | null = null

    function logout() {
      studioSession(user.value).clear()
      setAccessToken('')
      user.value = null
    }

    async function restoreSession() {
      if (user.value) return

      if (restorePromise) {
        await restorePromise
        return
      }

      restorePromise = (async () => {
        const token = getAccessToken()

        if (!token) return

        setAccessToken(token)

        try {
          user.value = await getCurrentUserApi()
        } catch {
          logout()
        }
      })()

      try {
        await restorePromise
      } finally {
        restorePromise = null
      }
    }

    async function login(
      form: LoginRequest,
    ) {
      logout()

      const result = await loginApi(form)

      setAccessToken(result.access_token)

      try {
        user.value = await getCurrentUserApi()
      } catch (error) {
        logout()
        throw error
      }
    }

    async function refreshUser() {
      user.value = await getCurrentUserApi()
    }

    return {
      user,
      isLoggedIn,
      canReview,
      canManageIam,
      canSandbox,
      login,
      logout,
      refreshUser,
      restoreSession,
      hasPermission,
    }
  },
)