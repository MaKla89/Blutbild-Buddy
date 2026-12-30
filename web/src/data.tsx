import {
  createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState,
} from 'react'
import {
  type Catalog, type Everything, get, isActive, type Marker, type Person, post, Refusal,
  type Report, type SavedText, type Task, type TextSet,
} from './api'
import { useWords } from './i18n'
import { useSignedIn } from './session'
import { Button, Notice } from './ui'

/** Loads an address and again on request. The newest answer wins. */
export function useLoad<T>(path: string | null) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<unknown>(null)
  const latest = useRef(0)
  const reload = useCallback(async () => {
    if (!path) return
    const mine = ++latest.current
    try {
      const found = await get<T>(path)
      if (mine === latest.current) {
        setData(found)
        setError(null)
      }
    } catch (caught) {
      if (mine === latest.current) setError(caught)
    }
  }, [path])
  useEffect(() => {
    setData(null)
    void reload()
  }, [reload])
  return { data, error, reload, setData }
}

// Background tasks of this account

type Tasks = {
  tasks: Task[]
  /** Whether a language model is set up. */
  model: boolean
  refresh: () => Promise<void>
  /** Goes up whenever a task ended or a text was finished while the page was open. */
  ended: number
}

const TasksContext = createContext<Tasks | null>(null)
const QUICK = 2_000
const SLOW = 15_000

/** Asks the server only while something is going on and the page is visible. */
export function TasksProvider(props: { children: ReactNode }) {
  const [state, setState] = useState<{ tasks: Task[]; model: boolean }>({ tasks: [], model: false })
  const [ended, setEnded] = useState(0)
  const active = useRef(new Set<string>())
  const written = useRef(0)
  const refresh = useCallback(async () => {
    const found = await get<{ tasks: Task[]; model: boolean }>('/tasks').catch(() => null)
    if (!found) return
    const now = new Set(found.tasks.filter(isActive).map((one) => one.id))
    // Long batches show every finished text at once.
    const texts = found.tasks.reduce((sum, one) => sum + (one.kind === 'texts' ? one.done : 0), 0)
    if ([...active.current].some((id) => !now.has(id)) || (now.size && texts > written.current))
      setEnded((count) => count + 1)
    active.current = now
    written.current = texts
    setState(found)
  }, [])
  useEffect(() => {
    void refresh()
  }, [refresh])
  const running = state.tasks.some((one) => one.state === 'waiting' || one.state === 'running')
  const waiting = state.tasks.some((one) => one.state === 'no_model')
  useEffect(() => {
    const look = () => document.visibilityState === 'visible' && void refresh()
    document.addEventListener('visibilitychange', look)
    const timer = running || waiting ? setInterval(look, running ? QUICK : SLOW) : undefined
    return () => {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', look)
    }
  }, [running, waiting, refresh])
  const value = useMemo(() => ({ ...state, refresh, ended }), [state, refresh, ended])
  return <TasksContext value={value}>{props.children}</TasksContext>
}

export function useTasks(): Tasks {
  const found = useContext(TasksContext)
  if (!found) throw new Error('outside of TasksProvider')
  return found
}

// Uploads. They go on while the user looks at another page.

/** The import that a table belongs to. */
export type TableKind = 'pressure' | 'glucose' | 'weight'

export type Upload = {
  id: number
  personId: string
  name: string
  state: 'sending' | 'done' | 'failed'
  error?: Refusal
}
type Uploads = {
  uploads: Upload[]
  send: (personId: string, files: Iterable<File>) => void
  forget: (id: number) => void
  // Tables with readings from home. They wait for their import, where a person checks them.
  tables: Table[]
  /** Finds out what the tables hold. Answers with the import of the first one. */
  addTables: (personId: string, files: File[]) => Promise<TableKind | null>
  /** The file of a report that holds readings from home, for each of these imports. */
  moveToImport: (personId: string, report: string, file: File, kinds: TableKind[]) => void
  dropTable: (id: number) => void
}
type Table = { id: number; personId: string; file: File; kind: TableKind }

/** Files that were uploaded as a report first, with its ID. */
const reportOf = new WeakMap<File, string>()
export const cameFrom = (file: File | null) => (file ? reportOf.get(file) : undefined)
/** After the import: the file leaves the reports. If that fails, a person can still delete it. */
export async function leaveReports(base: string, kind: TableKind, report?: string) {
  if (report) await post(`${base}/reports/${report}/home`, { table: kind }).catch(() => null)
}

const UploadsContext = createContext<Uploads | null>(null)
let nextUpload = 1

export function UploadsProvider(props: { children: ReactNode }) {
  const { refresh } = useTasks()
  const [uploads, setUploads] = useState<Upload[]>([])
  const queue = useRef(Promise.resolve())
  // After signing out nothing may go on, or it would be sent with the next account.
  const ending = useRef(new AbortController())
  useEffect(() => {
    if (ending.current.signal.aborted) ending.current = new AbortController()
    return () => ending.current.abort()
  }, [])
  const send = useCallback(
    (personId: string, files: Iterable<File>) => {
      for (const file of files) {
        const id = nextUpload++
        const change = (update: Partial<Upload>) =>
          setUploads((all) => all.map((one) => (one.id === id ? { ...one, ...update } : one)))
        setUploads((all) => [...all, { id, personId, name: file.name, state: 'sending' }])
        // One after the other, so that a small server is not flooded.
        const { signal } = ending.current
        queue.current = queue.current.then(async () => {
          if (signal.aborted) return
          try {
            await post(`/people/${personId}/reports?name=${encodeURIComponent(file.name)}`, file, signal)
            change({ state: 'done' })
            await refresh()
          } catch (error) {
            change({ state: 'failed', error: error instanceof Refusal ? error : new Refusal('failed') })
          }
        })
      }
    },
    [refresh],
  )
  const forget = useCallback(
    (id: number) => setUploads((all) => all.filter((one) => one.id !== id)),
    [],
  )
  const [tables, setTables] = useState<Table[]>([])
  const addTables = useCallback(
    async (personId: string, files: File[]) => {
      const { signal } = ending.current
      const waiting = files.map((file) => ({ id: nextUpload++, personId, file }))
      const ids = new Set(waiting.map((one) => one.id))
      setUploads((all) => [...all, ...waiting.map(({ id, file }) => ({ id, personId, name: file.name, state: 'sending' as const }))])
      const found: Table[] = []
      for (const one of waiting) {
        // If this fails, the import of blood pressure tries again and says why.
        const { kind } = await post<{ kind: TableKind }>(`/people/${personId}/tables`, one.file, signal)
          .catch(() => ({ kind: 'pressure' as const }))
        if (signal.aborted) return null
        found.push({ ...one, kind })
      }
      setUploads((all) => all.filter((one) => !ids.has(one.id)))
      setTables((all) => [...all, ...found])
      return found[0]?.kind ?? null
    },
    [],
  )
  const moveToImport = useCallback(
    (personId: string, report: string, file: File, kinds: TableKind[]) => {
      reportOf.set(file, report)
      setTables((all) => [
        ...all.filter((one) => cameFrom(one.file) !== report),
        ...kinds.map((kind) => ({ id: nextUpload++, personId, file, kind })),
      ])
    },
    [],
  )
  const dropTable = useCallback(
    (id: number) => setTables((all) => all.filter((one) => one.id !== id)),
    [],
  )
  const value = useMemo(
    () => ({ uploads, send, forget, tables, addTables, moveToImport, dropTable }),
    [uploads, send, forget, tables, addTables, moveToImport, dropTable],
  )
  return <UploadsContext value={value}>{props.children}</UploadsContext>
}

export function useUploads(): Uploads {
  const found = useContext(UploadsContext)
  if (!found) throw new Error('outside of UploadsProvider')
  return found
}

// Everything about the person that is open

export type Knowledge = {
  catalog: Catalog
  markers: Map<string, Marker>
  marker: (id: string | null, name?: string) => string
  area: (id: string) => string
  word: (id: string | null) => string
  pattern: (id: string | null) => string
}

export function useKnowledge(catalog: Catalog | null): Knowledge | null {
  const { language } = useWords()
  return useMemo(() => {
    if (!catalog) return null
    const names = (all: { id: string; name: { de: string; en: string } }[]) => {
      const map = new Map(all.map((one) => [one.id, one.name[language]]))
      return (id: string | null) => (id === null ? '' : (map.get(id) ?? id))
    }
    const marker = names(catalog.markers)
    const markers = new Map(catalog.markers.map((one) => [one.id, one]))
    return {
      catalog, markers, area: names(catalog.areas), word: names(catalog.words),
      pattern: names(catalog.patterns),
      marker: (id, name = '') => (id && markers.has(id) ? marker(id) : name || id || ''),
    }
  }, [catalog, language])
}

type PersonData = {
  person: Person
  canEdit: boolean
  base: string
  /** The address of a page about this person. */
  to: (page: string) => string
  knowledge: Knowledge
  everything: Everything
  reports: Report[]
  texts: TextSet
  text: (kind: SavedText['kind'], key: string) => SavedText | undefined
  reload: () => Promise<void>
  /** After a change of the medical knowledge. */
  reloadKnowledge: () => Promise<void>
  /** Saves something and loads everything again. Until then the pages show that they are old. */
  update: (work: () => Promise<unknown>) => Promise<void>
  /** Loads again if somebody else may have changed something in the meantime. */
  refresh: () => void
  updating: boolean
}
const OLD = 30_000
const PersonContext = createContext<PersonData | null>(null)

export function PersonProvider(props: { person: Person; children: ReactNode }) {
  const { person } = props
  const { t, language, problem } = useWords()
  const { ended } = useTasks()
  const { me } = useSignedIn()
  const { uploads } = useUploads()
  const base = `/people/${person.id}`
  const catalog = useLoad<Catalog>('/knowledge')
  const everything = useLoad<Everything>(`${base}/results`)
  const reports = useLoad<Report[]>(`${base}/reports`)
  const texts = useLoad<TextSet>(`${base}/texts?language=${language}`)
  const knowledge = useKnowledge(catalog.data)
  const [running, setRunning] = useState(0)
  const loaded = useRef(Date.now())
  const update = useCallback(
    async (work?: () => Promise<unknown>) => {
      setRunning((count) => count + 1)
      try {
        await work?.()
        loaded.current = Date.now()
        await Promise.all([everything.reload(), reports.reload(), texts.reload()])
      } finally {
        setRunning((count) => count - 1)
      }
    },
    [everything.reload, reports.reload, texts.reload],
  )
  const reload = useCallback(() => update(), [update])
  const refresh = useCallback(() => {
    if (Date.now() - loaded.current > OLD) void reload()
  }, [reload])
  // Back on this tab: another device or person may have imported something.
  useEffect(() => {
    const look = () => document.visibilityState === 'visible' && refresh()
    document.addEventListener('visibilitychange', look)
    return () => document.removeEventListener('visibilitychange', look)
  }, [refresh])
  // Another date of birth or sex can change every status, and another unit every value.
  const sent = uploads.filter((one) => one.state === 'done').length
  const trigger = `${ended} ${sent} ${person.birth_date} ${person.sex} ${JSON.stringify(me.units)}`
  const seen = useRef(trigger)
  useEffect(() => {
    if (seen.current === trigger) return
    seen.current = trigger
    void reload()
  }, [trigger, reload])

  const value = useMemo<PersonData | null>(
    () =>
      knowledge && everything.data && reports.data && texts.data
        ? {
            person, base, knowledge, reload, reloadKnowledge: catalog.reload, update, refresh, updating: running > 0, everything: everything.data, reports: reports.data,
            texts: texts.data, to: (page) => `/p/${person.id}/${page}`, canEdit: person.role !== 'view',
            text: (kind, key) =>
              texts.data?.texts.find((one) => one.kind === kind && one.key === key),
          }
        : null,
    [person, base, knowledge, reload, catalog.reload, update, refresh, running, everything.data, reports.data, texts.data],
  )
  const error = catalog.error ?? everything.error ?? reports.error ?? texts.error
  if (value)
    return (
      <PersonContext value={value}>
        {error !== null && (
          <Notice className="mb-5 flex flex-wrap items-center justify-between gap-x-6">
            <p role="alert">{t.common.old} {problem(error)}</p>
            <Button look="link" disabled={running > 0} onClick={() => void reload()}>{t.common.retry}</Button>
          </Notice>
        )}
        {props.children}
      </PersonContext>
    )
  if (error)
    return (
      <div className="grid justify-items-start gap-4">
        <p role="alert">{problem(error)}</p>
        <Button onClick={() => void Promise.all([catalog.reload(), reload()])}>{t.common.retry}</Button>
      </div>
    )
  return <p className="text-quiet">{t.common.loading}</p>
}

/** The names of markers and areas in the language around it. */
export function NamesInLanguage(props: { children: ReactNode }) {
  const found = usePerson()
  const knowledge = useKnowledge(found.knowledge.catalog)!
  const value = useMemo(() => ({ ...found, knowledge }), [found, knowledge])
  return <PersonContext value={value}>{props.children}</PersonContext>
}

export function usePerson(): PersonData {
  const found = useContext(PersonContext)
  if (!found) throw new Error('outside of PersonProvider')
  return found
}
