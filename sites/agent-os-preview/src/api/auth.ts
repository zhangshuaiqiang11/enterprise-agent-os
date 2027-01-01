import http from './http'

import type {
  LoginRequest,
  LoginResult,
  CurrentUserResult,
} from '../types'

export async function loginApi(
  body: LoginRequest,
) {
  const { data } = await http.post<LoginResult>(
    '/auth/login',
    body,
  )

  return data
}

export async function getCurrentUserApi() {
  const { data } = await http.get<CurrentUserResult>(
    '/auth/me',
  )

  const user = data?.user

  if (
    !user ||
    typeof user.username !== 'string' ||
    !Array.isArray(user.permissions)
  ) {
    throw new Error('用户信息解析异常')
  }

  return user
}