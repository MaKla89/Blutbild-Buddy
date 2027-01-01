/** Requests to the server. Every refusal becomes a Refusal with a code. */

export type Fault = { code: string; entry: string; detail: string }

/** Why something that was typed in may be wrong. */
export type Doubt = {
  code: 'duplicate' | 'decimal_point' | 'unlikely'
  same?: boolean
  text?: string
  unit?: string | null
  usual?: number | null
}

export class Refusal extends Error {
  constructor(
    readonly code: string,
    readonly details: {
      seconds?: number
      fields?: string[]
      reason?: string
      report?: string
      faults?: Fault[]
      doubts?: Doubt[]
    } = {},
  ) {
    super(code)
  }
}

let onSignedOut = () => {}
export function whenSignedOut(call: () => void) {
  onSignedOut = call
}

async function request<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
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
      signal,
    })
  } catch {
    throw new Refusal('offline')
  }
  const answer = await response.json().catch(() => null)
  if (response.ok && answer !== null) return answer as T
  if (response.status === 401) onSignedOut()
  throw new Refusal(answer?.error ?? 'failed', answer ?? {})
}

/** The original file of a report, to use it somewhere else in the app. */
export async function getFile(path: string, name: string): Promise<File> {
  const response = await fetch(`/api${path}`).catch(() => { throw new Refusal('offline') })
  if (response.status === 401) onSignedOut()
  if (!response.ok) throw new Refusal(((await response.json().catch(() => null)) as { error?: string } | null)?.error ?? 'failed')
  return new File([await response.blob()], name)
}

export const get = <T>(path: string) => request<T>('GET', path)
export const post = <T = unknown>(path: string, body?: unknown, signal?: AbortSignal) => request<T>('POST', path, body, signal)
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
  /** Marker to the unit in which this account wants to see it. */
  units: Record<string, string>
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
  /** The units to choose from, because the app can convert them. */
  choices: string[]
  /** The markers that share one choice. */
  family: string[]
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
  | 'not_readable' | 'not_judged' | 'undetermined' | 'no_range' | 'profile' | 'unit' | 'sign' | 'kind' | 'gray_zone'
  | 'not_fasting' | 'fasting_open'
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
  /** "08:10", only if it is known. */
  time: string | null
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
  /** Only checked by an AI review, or accepted unchecked, and not confirmed by a person. */
  ai: boolean
  /** A doctor explained why this one value is unusual. The status stays the same. */
  clarified: { date: string; note: string; by: string } | null
  /** What a person noted about it. */
  note: string
  /** Blood glucose from before the app asked whether the person was fasting. */
  fasting_open: boolean
  report_id: string | null
  status: Status
  reason: Unknown | ''
  notable: boolean
  act_soon: boolean
  // Outside the range on the side that means nothing for this marker.
  harmless: boolean
  area: string
  range: Range | null
  /** An average of home readings, not a printed value. */
  average: { first: string; days: number; readings: number; period: string } | null
  /** The number in the unit of its chart, if that is another one. */
  same?: { value: number; unit: string | null }
  /** What was printed or measured, if `value`, `unit` and `range` are in the chosen unit instead. */
  original?: { value: number; unit: string | null; range?: Range }
  /** Only for an HbA1c: the average blood glucose that usually belongs to it. */
  estimate?: { average: number; low: number; high: number; unit: string }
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
  /** As in a result. */
  ai: boolean
}
export type AreaState =
  | 'notable' | 'finding' | 'watch' | 'outdated' | 'nothing_open' | 'fine' | 'clarified' | 'partial' | 'not_judged' | 'no_data'
/** From single readings of the blood glucose at home. */
export type GlucoseReason = 'glucose_low' | 'glucose_low_once' | 'glucose_high' | 'glucose_high_once'
export type AreaReason =
  | 'notable' | 'finding' | 'outside' | 'trend' | 'nothing_open' | 'nothing' | 'unknown_names' | 'outdated'
  | 'was_outside' | 'no_core' | 'core_missing' | 'core_unclear' | 'fine' | 'clarified'
  | 'very_high' | 'very_high_once' | 'recent' | GlucoseReason
export type Area = {
  id: string
  status: AreaState
  reason: AreaReason
  markers: string[]
  findings: string[]
  results: number
  newest: string | null
  /** Markers outside the range that a doctor has explained. */
  clarified: string[]
}
export type Urgency = 'act' | 'discuss' | 'watch'
export type WeightReason = 'obesity' | 'loss' | 'fast_loss'
export type RiskReason =
  | 'act_limit' | 'notable' | 'again' | 'once' | 'above' | 'below' | 'rise' | 'fall' | 'pattern'
  | 'missing' | 'overdue' | 'due' | 'needed' | 'very_high' | 'very_high_once' | 'recent' | GlucoseReason | WeightReason
export type Risk = {
  key: string
  kind: 'outside' | 'trend' | 'change' | 'pattern' | 'missing' | 'finding' | 'readings'
  urgency: Urgency
  area: string
  reason: RiskReason
  markers: string[]
  results: string[]
  finding: string | null
  pattern: string | null
  urgency_known: boolean
  /** The markers without a checked limit, which are why the urgency is not known. */
  without_limit: string[]
  newest: string | null
  /** The numbers behind a risk from single readings. */
  detail:
    | { systolic: number; diastolic: number; day: string; count: number }
    | { value: number; unit: string; day: string; count: number }
    | {
        value: number; unit: string; day: string; count: number
        before_day: string; before_value: number; before_unit: string; percent: number
      }
    | null
  discussed: { date: string; note: string; by: string } | null
  /** The results that a doctor can explain. Once all are, the risk is settled. */
  to_clarify: string[]
  /** Only for the BMI, which is no result: what a doctor said about it, with the weight at that time. */
  clarified: {
    date: string; note: string; by: string
    value: number; unit: string; bmi: number
    /** The next class of the BMI, which opens the risk again. */
    next: number | null
    /** Why it does not count any more. */
    open_again: 'bmi' | 'weight' | 'removed' | null
  } | null
}
/** A change that the assistant suggests below an answer. */
export type Suggestion =
  | { kind: 'unclear'; state: 'open' }
  | {
      kind: 'not_used' | 'use_again' | 'correct' | 'clarified' | 'discussed'
      state: 'open' | 'done' | 'declined'
      /** The words of the person. */
      reason: string
      results?: string[]
      /** The results as they were, in the same order. */
      was?: { text: string; unit: string | null }[]
      risk?: string
      value?: string
      /** Those that the person ticked. */
      chosen?: string[]
    }
export type PersonalRange = { marker_id: string; printed: string; unit: string | null; note: string }
/** The dose from one day on, until the next step. */
export type MedicationStep = {
  id: number
  /** The first possible one, if only the month or the year is known. */
  day: string
  precision: 'day' | 'month' | 'year'
  /** 0: not taken any more. null: not known. */
  amount: number | null
  unit: string | null
  frequency:
    | 'daily' | 'twice' | 'three_times' | 'four_times' | 'alternate' | 'weekly' | 'two_weeks' | 'monthly'
    | 'quarterly' | 'half_yearly' | 'needed' | null
  reason: string
}
/** Its steps are in order, the oldest first. */
export type Medication = { id: string; name: string; substance: string; steps: MedicationStep[] }
export type Everything = {
  /** Ends with the averages of home readings. */
  results: Result[]
  /** How many blood pressure readings there are. */
  readings: number
  /** How many home blood glucose readings there are. */
  glucose_readings: number
  /** How many home weight readings there are. */
  weight_readings: number
  findings: Finding[]
  ranges: PersonalRange[]
  /** What is taken now comes first. */
  medications: Medication[]
  areas: Area[]
  /** The open ones. */
  risks: Risk[]
  /** A doctor has explained the results behind them. */
  settled: Risk[]
}

export type TaskState = 'waiting' | 'running' | 'no_model' | 'done' | 'failed' | 'stopped'
export type Task = {
  id: string
  kind: 'report' | 'review' | 'texts' | 'question' | 'test' | 'compare' | 'columns' | 'readings' | 'names' | 'recheck'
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
  state: 'waiting' | 'reading' | 'review' | 'home' | 'done' | 'failed'
  /** The imports that it seems to belong to, because it holds readings from home. */
  home: ('pressure' | 'glucose' | 'weight')[]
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
  /** After an AI review: what is answered counts, although the review is not finished. */
  live: boolean
  /** How many entries count that way without the confirmation of a person. */
  by_ai: number
  task: Task | null
}
/** Something of this report is still missing in the results. */
export const isIncomplete = (one: Report) => one.state === 'review' && (!one.live || one.open > 0)

export type Connection = {
  title: string; certainty: 'likely' | 'possible' | 'rule_out'
  explanation: string; fits: string; against: string; clarify: string
}

export type SavedText = {
  kind: 'explanation' | 'interpretation' | 'area' | 'risk' | 'overall' | 'holistic'
  key: string
  content: {
    text?: string; meaning?: string; consequences?: string; symptoms?: string; next_step?: string; sources?: string[]
    // The holistic analysis. `behind`: results, and findings as "finding:…".
    summary?: string; connections?: Connection[]; missing?: string; behind?: string[]
  }
  model: string
  created_at: string
  outdated: boolean
}
export type TextSet = { texts: SavedText[]; missing: { kind: SavedText['kind']; key: string }[] }

// Blood pressure and pulse from home

export type Pressure = { systolic: number; diastolic: number; pulse: number | null }
export type PeriodName = 'week' | 'month' | 'quarter' | 'year' | 'all'
export type Period = {
  name: PeriodName
  first: string
  last: string
  days: number
  readings: number
  average: Pressure
  morning: Pressure | null
  evening: Pressure | null
  /** Percent of the readings above the limit. */
  high: number
  before: Pressure | null
  enough: boolean
}
/** Each range goes from the lowest to the highest reading. */
export type ChartPoint = Pressure & {
  day: string
  readings: number
  systolic_range: [number, number]
  diastolic_range: [number, number]
}
export type PressureChart = { step: 'day' | 'week' | 'month'; points: ChartPoint[] }
export type PressureSummary = {
  count: number
  irregular: number
  limits: Partial<Record<keyof Pressure, { low: number | null; high: number | null; source: Range['source'] }>>
  periods: Period[]
  blocks: { high: number; all: number }
  charts: Partial<Record<'quarter' | 'year' | 'all', PressureChart>>
  /** The last twelve months in few points, for the report. */
  simple: PressureChart | null
  files: ImportedFile[]
}
export type Reading = Pressure & {
  id: number
  day: string
  time: string | null
  part: '' | 'morning' | 'evening'
  irregular: boolean
  note: string
}
export type ColumnRole =
  | '' | 'date' | 'time' | 'systolic' | 'diastolic' | 'both' | 'pulse' | 'irregular' | 'note'
/** How an imported file was understood. The same for every kind of reading from home. */
export type ImportPreview<Role extends string> = {
  /** null: the heading is unknown. */
  columns: (Role | null)[]
  /** The headings were known and the rows fit. */
  certain: boolean
  usable: boolean
  /** Whether the day or the month comes first. `either`: the file does not say. */
  order: 'day' | 'month' | 'either' | null
  headings: string[]
  rows: string[][]
  readings: number
  new: number
  /** Deleted here before. */
  removed: number
  first: string | null
  last: string | null
  problems: {
    row: number
    code: 'numbers' | 'date' | 'future' | 'early' | 'odd' | 'context' | 'unit'
    text: string
    sheet: string
  }[]
  problem_count: number
  /** Other sheets, which are not used. */
  skipped: string[]
}
/** One reading that the language model copied from a file. */
export type CopiedRow = {
  cells: Record<string, string>
  /** What fixed rules or a second reading could not confirm. */
  doubts: ('unsure' | 'value' | 'day' | 'time' | 'differs' | 'once')[]
  line: number
  source: string
  page?: number
  /** What the second reading of a photo says. */
  other: Record<string, string> | null
}
export type Copied = {
  name: string
  /** The file was uploaded as this report first. */
  report?: string
  /** Pictures to compare with. 0: the rows name their line instead. */
  pages: number
  rows: CopiedRow[]
  /** Lines with numbers, but without a reading. */
  left: { line: number; text: string }[]
  left_count: number
}
export type ImportedFile = {
  id: string; name: string; at: string; by: string; readings: number
  first: string | null; last: string | null
}
export type ReadingsPreview = ImportPreview<ColumnRole> & {
  kind: 'csv' | 'xlsx' | 'pdf' | 'copied'
  /** Probably saved already, with a clock that differs by so many hours. */
  shifted: { count: number; hours: number } | null
  examples: Omit<Reading, 'id'>[]
  average: Pressure | null
}

// Home blood glucose from a meter

export type GlucoseContext = 'fasting' | 'before_meal' | 'after_meal' | 'bedtime' | 'random'
export type GlucoseReading = {
  id: number
  day: string
  time: string | null
  context: GlucoseContext
  value: number
  unit: string
  note: string
  file_id: string | null
}
export type GlucoseAverage = {
  id: string
  marker_id: string
  date: string
  value: number
  unit: string
  first: string
  days: number
  readings: number
  period: string
}
type Bounds = { low: number | null; high: number | null }
/** A laboratory value beside the readings, in their unit. It is in no average. */
export type GlucoseLab = { id: string; day: string; time: string | null; value: number }
/** The average of a day, a week or a month, with the lowest and highest reading behind it. */
export type ValuePoint = { day: string; readings: number; average: number; most: number; least: number }
/** One context over time, in the chosen unit or in the one of its newest reading. */
export type GlucoseCourse = {
  context: GlucoseContext
  marker_id: string
  unit: string
  count: number
  /** The personal target from a doctor. */
  target: Bounds | null
  /** Beyond these a single reading is a risk. */
  limits: Bounds
  charts: Partial<Record<'quarter' | 'year' | 'all', { step: PressureChart['step']; points: ValuePoint[]; lab: GlucoseLab[] }>>
  /** As for the blood pressure. */
  simple: { step: PressureChart['step']; points: ValuePoint[] } | null
}
export type GlucoseSummary = {
  count: number
  courses: GlucoseCourse[]
  averages: GlucoseAverage[]
  /** Whether the readings before the newest HbA1c fit it. */
  hba1c: {
    result_id: string
    from: string
    to: string
    state: 'few' | 'one_sided' | 'no_table' | 'fits' | 'lower' | 'higher'
    readings: number
    days: number
    unit: string
    average: number | null
    expected: { average: number; low: number; high: number } | null
  } | null
  files: ImportedFile[]
}
export type GlucoseColumnRole = '' | 'date' | 'time' | 'value' | 'unit' | 'context' | 'note'
export type GlucosePreview = ImportPreview<GlucoseColumnRole> & {
  kind: 'csv' | 'xlsx' | 'copied'
  examples: Omit<GlucoseReading, 'id' | 'file_id'>[]
}

// Weight from a scale at home

export type WeightUnit = 'kg' | 'lb'
export type WeightReading = {
  id: number
  day: string
  time: string | null
  value: number
  unit: WeightUnit
  /** As it was saved, if the account prefers the other unit. */
  original?: { value: number; unit: WeightUnit }
  note: string
  file_id: string | null
}
export type WeightCourseChart = {
  step: PressureChart['step']
  points: ValuePoint[]
}
export type WeightSummary = {
  count: number
  /** The preferred unit of the account, or else the one of the newest reading. */
  unit: WeightUnit
  newest: { day: string; time: string | null; value: number; unit: WeightUnit } | null
  /** The old profile value, only until the first series entry exists. It has no date. */
  fallback_kg: number | null
  bmi: {
    value: number
    category: 'underweight' | 'normal' | 'overweight' | 'obesity' | null
    adult: boolean
    day: string | null
    fallback: boolean
  } | null
  charts: Partial<Record<'quarter' | 'year' | 'all', WeightCourseChart>>
  /** The last twelve months in few points, for the report on paper. */
  simple: WeightCourseChart | null
  files: ImportedFile[]
}
export type WeightColumnRole = '' | 'date' | 'time' | 'value' | 'unit' | 'note'
export type WeightPreview = ImportPreview<WeightColumnRole> & {
  kind: 'csv' | 'xlsx' | 'copied'
  examples: Omit<WeightReading, 'id' | 'file_id'>[]
}
