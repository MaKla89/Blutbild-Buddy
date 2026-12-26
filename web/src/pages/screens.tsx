import { Navigate, useParams } from 'react-router'
import type { Person } from '../api'
import { BodyMap } from '../BodyMap'
import { useWords } from '../i18n'
import { isScreen, type Screen } from '../Shell'
import { useSignedIn } from '../session'
import type { Texts } from '../texts.en'
import { Button, Notice, PageTitle } from '../ui'
import { useNavigate } from 'react-router'

/** All screens of one person. A change of the person starts every screen anew. */
export function PersonScreens() {
  const { personId, screen } = useParams()
  const { people } = useSignedIn()
  const person = people.find((one) => one.id === personId)
  if (!person) return <NoAccess />
  if (!isScreen(screen)) return <Navigate replace to={`/p/${person.id}/overview`} />
  const key = `${person.id}-${screen}`
  return screen === 'overview' ? (
    <Overview key={key} person={person} />
  ) : (
    <Later key={key} screen={screen} />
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

function ComesLater() {
  const { t } = useWords()
  return (
    <Notice className="mt-6 max-w-[68ch]">
      <strong className="font-semibold">{t.screens.soon}.</strong> {t.screens.preview}
    </Notice>
  )
}

function Later(props: { screen: Exclude<Screen, 'overview'> }) {
  const { t } = useWords()
  return (
    <>
      <PageTitle>{t.nav[props.screen]}</PageTitle>
      <p className="mt-2.5 max-w-[68ch] text-quiet">{t.screens[props.screen]}</p>
      <ComesLater />
    </>
  )
}

function Overview(props: { person: Person }) {
  const { t } = useWords()
  const areas = Object.keys(t.areas) as (keyof Texts['areas'])[]
  return (
    <>
      <PageTitle>{t.screens.overviewTitle(props.person.name)}</PageTitle>
      <p className="mt-2.5 max-w-[68ch] text-quiet">{t.screens.overview}</p>
      <ComesLater />
      <hr className="mt-6 border-edge" />
      <div className="mt-7 flex flex-wrap items-start gap-x-10 gap-y-8">
        <section className="min-w-0 flex-[1_1_280px]">
          <h2 className="border-b border-line px-3 pb-1.5 text-[13px] font-medium text-quiet">
            {t.screens.areas}
          </h2>
          <ul>
            {areas.map((area) => (
              <li key={area} className="flex min-h-11 items-center gap-3 border-b border-line px-3 py-1.5">
                <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true" className="shrink-0">
                  <circle cx="10" cy="10" r="7" fill="none" stroke="var(--none)" strokeWidth="2" strokeDasharray="3 3.300" />
                </svg>
                <span className="min-w-0 flex-1">{t.areas[area]}</span>
                <span className="text-right text-[13px] text-quiet">{t.screens.noData}</span>
              </li>
            ))}
          </ul>
        </section>
        <div className="min-w-0 flex-[1_1_320px] max-md:order-first">
          <BodyMap />
        </div>
      </div>
    </>
  )
}
