import {
  createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState,
} from 'react'
import { get, type Me, type Person, Refusal, whenSignedOut } from './api'

type State =
  | { kind: 'loading' }
  | { kind: 'offline' }
  | { kind: 'setup' }
  | { kind: 'signed-out'; restored?: boolean }
  | { kind: 'ready'; me: Me; people: Person[] }

type Session = { state: State; reload: () => Promise<void>; signedOut: (restored?: boolean) => void }

const Context = createContext<Session | null>(null)

/** How often an open page checks that access still exists. */
const CHECK_EVERY = 30_000

export function SessionProvider(props: { children: ReactNode }) {
  const [state, setState] = useState<State>({ kind: 'loading' })
  // Only the newest answer counts, whichever arrives last.
  const latest = useRef(0)

  /** `restored`: because a backup took the place of all data. */
  const signedOut = useCallback((restored = false) => {
    latest.current += 1
    setState({ kind: 'signed-out', restored })
  }, [])

  const reload = useCallback(async () => {
    const mine = ++latest.current
    let next: State
    try {
      const [me, people] = await Promise.all([get<Me>('/me'), get<Person[]>('/people')])
      next = { kind: 'ready', me, people }
    } catch (error) {
      if (error instanceof Refusal && error.code === 'signed_out') {
        const start = await get<{ setup: boolean }>('/start').catch(() => null)
        next = { kind: start?.setup ? 'setup' : 'signed-out' }
      } else next = { kind: 'offline' }
    }
    if (mine !== latest.current && next.kind === 'ready') return
    setState((before) =>
      // A short interruption keeps the page; its next request will tell.
      next.kind === 'offline' && before.kind === 'ready' ? before : next,
    )
  }, [])

  useEffect(() => {
    void reload()
  }, [reload])

  const ready = state.kind === 'ready'
  useEffect(() => {
    whenSignedOut(ready ? signedOut : () => {})
    if (!ready) return
    const check = () => {
      if (document.visibilityState === 'visible') void reload()
    }
    const timer = setInterval(check, CHECK_EVERY)
    document.addEventListener('visibilitychange', check)
    return () => {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', check)
    }
  }, [ready, reload, signedOut])

  const session = useMemo(() => ({ state, reload, signedOut }), [state, reload, signedOut])
  return <Context value={session}>{props.children}</Context>
}

export function useSession(): Session {
  const session = useContext(Context)
  if (!session) throw new Error('outside of SessionProvider')
  return session
}

/** For everything that is only shown to someone who is signed in. */
export function useSignedIn() {
  const { state, reload, signedOut } = useSession()
  if (state.kind !== 'ready') throw new Error('nobody is signed in')
  return { me: state.me, people: state.people, reload, signedOut }
}

/** The person that was open last, in this tab or else in this browser. */
export const lastPerson = {
  key: (accountId: string) => `bb-person-${accountId}`,
  get(accountId: string): string | null {
    try {
      return sessionStorage.getItem(this.key(accountId)) ?? localStorage.getItem(this.key(accountId))
    } catch {
      return null
    }
  },
  set(accountId: string, personId: string) {
    try {
      sessionStorage.setItem(this.key(accountId), personId)
      localStorage.setItem(this.key(accountId), personId)
    } catch {
      // Private windows may forbid it. The first person is used then.
    }
  },
}
