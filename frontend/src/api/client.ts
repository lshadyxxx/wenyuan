let csrfToken = ''
export function setCsrfToken(value: string) { csrfToken = value }

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code: string,
    readonly requestId?: string,
    readonly details?: Record<string, unknown>,
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(path, {
      ...init,
      credentials: 'same-origin',
      headers: { ...(init?.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }), ...(csrfToken ? { 'X-CSRF-Token': csrfToken } : {}), ...init?.headers },
    })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new ApiError('无法连接后端服务，请检查服务状态后重试。', 0, 'network_error')
  }

  const body = await response.json().catch(() => null)
  if (!response.ok) {
    if (response.status === 401 && path !== '/api/v1/auth/login' && location.pathname !== '/login') {
      location.replace('/login')
    } else if (body?.code === 'password_change_required' && location.pathname !== '/account/password') {
      location.replace('/account/password')
    }
    throw new ApiError(
      body?.message || `请求失败（${response.status}）`,
      response.status,
      body?.code || 'request_failed',
      body?.request_id,
      body?.details,
    )
  }
  return body as T
}
