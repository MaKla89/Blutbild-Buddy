import { type ComponentType, lazy, type ReactNode, Suspense } from 'react'
import { Navigate, useNavigate, useParams } from 'react-router'
import { PersonProvider } from '../data'
import { useWords } from '../i18n'
import { isScreen, type Screen } from '../Shell'
import { useSignedIn } from '../session'
import { Button, PageTitle } from '../ui'
import { Overview } from './overview'

const page = <K extends string>(load: () => Promise<Record<K, ComponentType>>, name: K) =>
  lazy(async () => ({ default: (await load())[name] }))

const SCREENS: Record<Screen | 'doctor', ComponentType> = {
  overview: Overview,
  risks: page(() => import('./risks'), 'Risks'),
  trends: page(() => import('./trends'), 'Trends'),
  results: page(() => import('./results'), 'Results'),
  reports: page(() => import('./reports'), 'Reports'),
  assistant: page(() => import('./assistant'), 'Assistant'),
  doctor: page(() => import('./doctor'), 'DoctorReport'),
}

/** All screens of one person. A change of the person starts every screen anew. */
export function PersonScreens() {
  const { personId, screen } = useParams()
  const { people } = useSignedIn()
  const person = people.find((one) => one.id === personId)
  if (!person) return <NoAccess />
  if (!isScreen(screen) && screen !== 'doctor') return <Navigate replace to={`/p/${person.id}/overview`} />
  const Shown = SCREENS[screen]
  return (
    <PersonProvider key={person.id} person={person}>
      <Waiting>
        <Shown />
      </Waiting>
    </PersonProvider>
  )
}

export function Waiting(props: { children: ReactNode }) {
  const { t } = useWords()
  return (
    <Suspense fallback={<p className="text-quiet">{t.common.loading}</p>}>{props.children}</Suspense>
  )
}

function NoAccess() {
  const { t } = useWords()
  const navigate = useNavigate()
  return (
    <>
      <PageTitle>{t.notice.lost}</PageTitle>
      <Button className="mt-5" onClick={() => navigate('/', { replace: true })}>
        {t.nav.overview}
      </Button>
    </>
  )
}
