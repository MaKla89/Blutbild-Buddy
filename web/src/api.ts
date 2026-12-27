/** Requests to the server. Every refusal becomes a Refusal with a code. */

export type Fault = { code: string; entry: string; detail: string }

export class Refusal extends Error {
  constructor(
    readonly code: string,
    readonly details: {
      seconds?: number
      fields?: string[]
      reason?: string
      report?: string
      faults?: Fault[]
    } = {},
  ) {
    super(code)
  }
}

let onSignedOut = () => {}
export function whenSignedOut(call: () => void) {
  onSignedOut = call
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const file = body instanceof Blob
  let response: Response
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: {
        'X-Blutbild-Buddy': '1',
        ...(body === undefined || file ? {} : { 'Content-Type': 'application/json' }),
      },
      body: body === undefined ? undefined : file ? body : JSON.stringify(body),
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

export type Name = { de: string; en: string }
export type Marker = {
  id: string
  name: Name
  spellings: string[]
  material: string
  area: string
  unit: string | null
  units: string[]
  results: string[]
  judged: boolean
  related: string[]
}
export type Catalog = {
  markers: Marker[]
  words: { id: string; name: Name }[]
  units: string[]
  areas: { id: string; name: Name; core: string[] }[]
  patterns: { id: string; name: Name }[]
  rules: Record<string, number>
}

export type Status = 'within' | 'above' | 'below' | 'expected' | 'unexpected' | 'unknown'
export type Unknown =
  | 'not_readable' | 'not_judged' | 'undetermined' | 'no_range' | 'profile' | 'unit' | 'sign' | 'kind'
export type Range = {
  source: 'personal' | 'printed' | 'local' | 'default'
  low: number | null
  high: number | null
  unit: string | null
  words: string[]
  titer: number | null
  checked: boolean
}
export type Result = {
  id: string
  marker_id: string | null
  name: string
  date: string
  date_source: 'sample' | 'report'
  kind: 'number' | 'words' | 'titer' | 'none'
  sign: '<' | '>' | null
  value: number | null
  word: string | null
  titer: number | null
  unit: string | null
  text: string
  used: boolean
  corrected: boolean
  report_id: string | null
  status: Status
  reason: Unknown | ''
  notable: boolean
  act_soon: boolean
  range: Range | null
  /** The value in the unit of the newest one, if that is another unit. */
  same?: { value: number; unit: string | null }
}
export type FollowUp = 'needed' | 'planned' | 'none'
export type Finding = {
  id: string
  date: string
  title: string
  quote: string
  area: string
  follow_up: FollowUp
  due: string | null
  note: string
  report_id: string | null
  page: number | null
}
export type AreaState =
  | 'notable' | 'finding' | 'watch' | 'outdated' | 'nothing_open' | 'fine' | 'partial' | 'no_data'
export type AreaReason =
  | 'notable' | 'finding' | 'outside' | 'trend' | 'nothing_open' | 'nothing' | 'outdated'
  | 'was_outside' | 'no_core' | 'core_missing' | 'core_unclear' | 'fine'
export type Area = {
  id: string
  status: AreaState
  reason: AreaReason
  markers: string[]
  findings: string[]
  results: number
  newest: string | null
}
export type Urgency = 'act' | 'discuss' | 'watch'
export type RiskReason =
  | 'act_limit' | 'notable' | 'again' | 'once' | 'above' | 'below' | 'rise' | 'fall' | 'pattern'
  | 'missing' | 'overdue' | 'due' | 'needed'
export type Risk = {
  key: string
  kind: 'outside' | 'trend' | 'change' | 'pattern' | 'missing' | 'finding'
  urgency: Urgency
  area: string
  reason: RiskReason
  markers: string[]
  results: string[]
  finding: string | null
  pattern: string | null
  urgency_known: boolean
  newest: string | null
  discussed: { date: string; note: string; by: string } | null
}
export type PersonalRange = { marker_id: string; printed: string; unit: string | null; note: string }
export type Everything = {
  results: Result[]
  findings: Finding[]
  ranges: PersonalRange[]
  areas: Area[]
  risks: Risk[]
}

export type TaskState = 'waiting' | 'running' | 'no_model' | 'done' | 'failed' | 'stopped'
export type Task = {
  id: string
  kind: 'report' | 'texts' | 'question' | 'test' | 'compare'
  state: TaskState
  done: number
  total: number | null
  error: string | null
  outcome: Record<string, unknown> | null
  stop: boolean
  person_id: string | null
  person: string | null
  report_id: string | null
  next_try_at: string | null
  created_at: string
  finished_at: string | null
  account?: string
  items: [SavedText['kind'], string][] | null
}
export const isActive = (task: Task) => ['waiting', 'running', 'no_model'].includes(task.state)

export type Report = {
  id: string
  file_name: string
  kind: string
  size: number
  pages: number | null
  state: 'waiting' | 'reading' | 'review' | 'done' | 'failed'
  error: string | null
  date: string | null
  date_source: 'sample' | 'report'
  lab: string
  created_at: string
  created_by: string
  imported_at: string | null
  imported_by: string | null
  entries: number
  open: number
  results: number
  task: Task | null
}

export type SavedText = {
  kind: 'explanation' | 'interpretation' | 'area' | 'risk' | 'overall'
  key: string
  content: { text?: string; meaning?: string; consequences?: string; next_step?: string }
  model: string
  created_at: string
  outdated: boolean
}
export type TextSet = { texts: SavedText[]; missing: { kind: SavedText['kind']; key: string }[] }
