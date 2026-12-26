/** Requests to the server. Every refusal becomes a Refusal with a code. */

export class Refusal extends Error {
  constructor(
    readonly code: string,
    readonly details: { seconds?: number; fields?: string[] } = {},
  ) {
    super(code)
  }
}

let onSignedOut = () => {}
export function whenSignedOut(call: () => void) {
  onSignedOut = call
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  let response: Response
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: {
        'X-Blutbild-Buddy': '1',
        ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new Refusal('offline')
  }
  const answer = await response.json().catch(() => null)
  if (response.ok && answer !== null) return answer as T
  if (response.status === 401) onSignedOut()
  throw new Refusal(answer?.error ?? 'failed', answer ?? {})
}

export const get = <T>(path: string) => request<T>('GET', path)
export const post = <T = unknown>(path: string, body?: unknown) => request<T>('POST', path, body)
export const patch = <T = unknown>(path: string, body: unknown) => request<T>('PATCH', path, body)
export const put = <T = unknown>(path: string, body: unknown) => request<T>('PUT', path, body)
export const remove = <T = unknown>(path: string) => request<T>('DELETE', path)

export type Role = 'owner' | 'edit' | 'view'
export type Sex = 'female' | 'male' | 'diverse'

export type Me = {
  id: string
  name: string
  is_admin: boolean
  language: 'de' | 'en' | null
  theme: 'dark' | 'light' | null
  password_changed_at: string
  reset_notice_at: string | null
  version: string
}

export type Person = {
  id: string
  name: string
  birth_date: string | null
  sex: Sex | null
  height_cm: number | null
  weight_kg: number | null
  context: string
  role: Role
  owner: string
  shares?: { account_id: string; name: string; role: 'view' | 'edit' }[]
}
