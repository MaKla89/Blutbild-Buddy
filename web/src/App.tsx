import { Component, lazy, type ReactNode, Suspense, useEffect } from 'react'
import { Navigate, Route, Routes, useLocation } from 'react-router'
import { TasksProvider, UploadsProvider } from './data'
import { browserLanguage, LanguageProvider, useWords } from './i18n'
import { LinkPage, SetupPage, SignInPage } from './pages/entry'
import { PersonScreens } from './pages/screens'
import { WelcomePage } from './pages/welcome'
import { lastPerson, useSession, useSignedIn } from './session'
import { Shell } from './Shell'
import { useScrollPlace } from './scroll'
import { applyTheme } from './theme'
import { Button } from './ui'

const SettingsPages = lazy(() =>
  import('./pages/settings').then((page) => ({ default: page.SettingsPages })),
)

/** Keeps an error in one page from taking the whole app down. */
class Safely extends Component<
  { children: ReactNode; message: ReactNode; place: string }, { broken: boolean; place: string }
> {
  state = { broken: false, place: this.props.place }
  static getDerivedStateFromError() {
    return { broken: true }
  }
  static getDerivedStateFromProps(props: { place: string }, state: { place: string }) {
    // Another page gets another try.
    return props.place === state.place ? null : { place: props.place, broken: false }
  }
  render() {
    return this.state.broken ? this.props.message : this.props.children
  }
}

export function App() {
  const { state } = useSession()
  const me = state.kind === 'ready' ? state.me : null
  useEffect(() => {
    if (me) applyTheme(me.theme)
  }, [me?.theme, me])
  return (
    <LanguageProvider language={me?.language ?? browserLanguage()}>
      <Entry />
    </LanguageProvider>
  )
}

function Entry() {
  const { state, reload } = useSession()
  const { t } = useWords()
  const { pathname } = useLocation()
  useScrollPlace()
  // A link that works once also opens while someone else is signed in here.
  if (pathname === '/link') return <LinkPage />
  if (state.kind === 'loading') return <p className="p-8 text-quiet">{t.common.loading}</p>
  if (state.kind === 'offline')
    return (
      <main className="grid gap-4 p-8">
        <p>{t.notice.offline}</p>
        <div>
          <Button onClick={reload}>{t.common.retry}</Button>
        </div>
      </main>
    )
  if (state.kind === 'setup') return <SetupPage />
  if (state.kind === 'signed-out') return <SignInPage />
  return (
    // Another account starts with nothing of the one before.
    <TasksProvider key={state.me.id}>
    <UploadsProvider>
    <Shell>
      <Safely
        place={pathname}
        message={
          <div role="alert" className="grid justify-items-start gap-4">
            <p>{t.notice.broken}</p>
            <Button onClick={() => location.reload()}>{t.notice.reload}</Button>
          </div>
        }
      >
      <Suspense fallback={<p className="text-quiet">{t.common.loading}</p>}>
      <Routes>
        <Route path="/p/:personId/:screen/*" element={<PersonScreens />} />
        <Route path="/settings/*" element={<SettingsPages />} />
        <Route path="/welcome" element={<WelcomePage />} />
        <Route path="*" element={<Home />} />
      </Routes>
      </Suspense>
      </Safely>
    </Shell>
    </UploadsProvider>
    </TasksProvider>
  )
}

function Home() {
  const { me, people } = useSignedIn()
  const last = lastPerson.get(me.id)
  const person = people.find((one) => one.id === last) ?? people[0]
  return <Navigate replace to={person ? `/p/${person.id}/overview` : '/welcome'} />
}
