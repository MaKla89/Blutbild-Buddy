import { useEffect } from 'react'
import { Navigate, Route, Routes, useLocation } from 'react-router'
import { TasksProvider, UploadsProvider } from './data'
import { browserLanguage, LanguageProvider, useWords } from './i18n'
import { LinkPage, SetupPage, SignInPage } from './pages/entry'
import { PersonScreens } from './pages/screens'
import { SettingsPages } from './pages/settings'
import { WelcomePage } from './pages/welcome'
import { lastPerson, useSession, useSignedIn } from './session'
import { Shell } from './Shell'
import { applyTheme } from './theme'
import { Button } from './ui'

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
    <TasksProvider>
    <UploadsProvider>
    <Shell>
      <Routes>
        <Route path="/p/:personId/:screen/*" element={<PersonScreens />} />
        <Route path="/settings/*" element={<SettingsPages />} />
        <Route path="/welcome" element={<WelcomePage />} />
        <Route path="*" element={<Home />} />
      </Routes>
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
