import { Menu } from '@base-ui/react/menu'
import { type ReactNode, useEffect, useRef } from 'react'
import { Link, NavLink, useLocation, useNavigate } from 'react-router'
import { patch, type Person, post } from './api'
import { useUploads } from './data'
import { useWords } from './i18n'
import { lastPerson, useSignedIn } from './session'
import { applyTheme, currentTheme } from './theme'
import { Button, Message, Notice, useAction } from './ui'

const SCREENS = ['overview', 'trends', 'risks', 'results', 'reports', 'assistant'] as const
/** A phone has room for five at the bottom. The assistant is in the bar at the top there. */
const BOTTOM = SCREENS.filter((one) => one !== 'assistant')
export type Screen = (typeof SCREENS)[number]
export const isScreen = (name?: string): name is Screen => SCREENS.includes(name as Screen)

/** Tables, charts and lists beside their details get the width of a large screen.
 *  Pages that are mostly text or a form stay narrow. */
const WIDE = /^\/p\/[^/]+\/(overview|trends|risks|results|reports)(\/|$)/

const ICONS: Record<Screen, string> = {
  overview: 'M3 9.500 10 3.500l7 6M5 8.500V16.500h10V8.500',
  trends: 'M2.500 14 7.500 8.500l3.500 3L17.500 5M13 5h4.500v4.500',
  risks: 'M10 3 18 16.500H2ZM10 8v4M10 14.300v.1',
  results: 'M3 16.500h14M5.500 13V9M10 13V4M14.500 13V7',
  reports: 'M5 2.500h7l3.500 3.500v11.500H5ZM8 9.500h5M8 13h5',
  assistant: 'M3 4h14v10H9l-4 3v-3H3Z',
}

export function age(birthDate: string | null, today = new Date()): number | null {
  if (!birthDate) return null
  const [year = 0, month = 0, day = 0] = birthDate.split('-').map(Number)
  const before =
    today.getMonth() + 1 < month || (today.getMonth() + 1 === month && today.getDate() < day)
  return today.getFullYear() - year - (before ? 1 : 0)
}

function withAge(person: Person) {
  const years = age(person.birth_date)
  return years === null ? person.name : `${person.name}, ${years}`
}

/** The person in the address, or else the one that was open last. */
function useCurrentPerson(): Person | undefined {
  const { me, people } = useSignedIn()
  const { pathname } = useLocation()
  const inAddress = pathname.match(/^\/p\/([^/]+)/)?.[1]
  const wanted = inAddress ?? lastPerson.get(me.id)
  const found = people.find((one) => one.id === wanted)
  const person = found ?? (inAddress ? undefined : people[0])
  useEffect(() => {
    if (inAddress && found) lastPerson.set(me.id, found.id)
  }, [inAddress, found, me.id])
  return person
}

export function Shell(props: { children: ReactNode }) {
  const { t, dateTime } = useWords()
  const { me, reload, signedOut } = useSignedIn()
  const leaving = useAction()
  const flipTheme = useFlipTheme()
  const person = useCurrentPerson()
  const wide = WIDE.test(useLocation().pathname)
  const to = (screen: Screen) => (person ? `/p/${person.id}/${screen}` : '/welcome')

  return (
    <>
      <a
        href="#content"
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-10 focus:rounded-md focus:bg-text focus:px-4 focus:py-3 focus:text-bg"
      >
        {t.nav.skip}
      </a>
      <header className="print:hidden border-b border-line">
      <div className="mx-auto flex max-w-[2240px] flex-wrap items-center gap-x-6 gap-y-1 px-[clamp(16px,2.4vw,32px)] py-2">
        <Link to="/" className="text-lg font-semibold tracking-tight max-xl:hidden">
          Blutbild-Buddy
        </Link>
        {person && (
          <nav aria-label={t.nav.main} className="flex flex-wrap gap-x-5 text-quiet max-md:hidden">
            {SCREENS.map((screen) => (
              <TopLink key={screen} to={to(screen)} name={t.nav[screen]} />
            ))}
          </nav>
        )}
        <div className="ml-auto flex min-w-0 items-center gap-1.5">
          {person && (
            <NavLink
              to={to('assistant')}
              aria-label={t.nav.assistant}
              title={t.nav.assistant}
              className={({ isActive }) =>
                `grid size-11 shrink-0 place-items-center md:hidden ${isActive ? 'text-accent' : 'text-quiet'}`
              }
            >
              <Icon screen="assistant" />
            </NavLink>
          )}
          <NavLink
            to="/settings"
            aria-label={t.nav.settings}
            title={t.nav.settings}
            className={({ isActive }) =>
              `grid size-11 shrink-0 place-items-center ${isActive ? 'text-accent' : 'text-quiet'}`
            }
          >
            <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
              <path d="M2 6h9M15.500 6H18M2 14h2.500M9 14h9" />
              <circle cx="13.200" cy="6" r="2.200" />
              <circle cx="6.800" cy="14" r="2.200" />
            </svg>
          </NavLink>
          <button
            type="button"
            onClick={flipTheme}
            aria-label={t.nav.theme}
            title={t.nav.theme}
            className="grid size-11 shrink-0 place-items-center text-quiet max-md:hidden"
          >
            <ThemeIcon />
          </button>
          <PersonMenu
            person={person}
            leaving={leaving.busy}
            signOut={() => leaving.run(async () => { await post('/sign-out'); signedOut() })}
          />
          {person && person.role !== 'view' && <UploadButton person={person} />}
        </div>
      </div>
      </header>

      <main
        id="content"
        tabIndex={-1}
        // isolate: the fixed headings of a table stay below the navigation, menus and dialogs.
        className={`isolate mx-auto ${wide ? 'max-w-[2240px]' : 'max-w-[1296px]'} px-[clamp(16px,2.4vw,32px)] pt-7 pb-8 outline-none max-md:pb-28 print:max-w-none print:p-0`}
      >
        {/* Not in the menu: that is closed by then, and only entries may be in it. */}
        {leaving.error && <div className="mb-6 print:hidden"><Message text={leaving.error} /></div>}
        {me.reset_notice_at && (
          <Notice className="mb-6 flex flex-wrap items-center gap-x-6 print:hidden">
            <p className="flex-[1_1_320px]">{t.notice.reset(dateTime(me.reset_notice_at))}</p>
            <Button look="link" onClick={() => post('/me/notice-seen').then(reload, () => {})}>
              {t.notice.seen}
            </Button>
          </Notice>
        )}
        {props.children}
      </main>

      {person && (
        <nav
          aria-label={t.nav.main}
          className="print:hidden fixed inset-x-0 bottom-0 grid grid-cols-5 border-t border-line bg-bg pb-[env(safe-area-inset-bottom)] md:hidden"
        >
          {BOTTOM.map((screen) => (
            <NavLink
              key={screen}
              to={to(screen)}
              className={({ isActive }) =>
                `flex min-h-14 min-w-0 flex-col items-center justify-center gap-0.5 text-[11px] ${isActive ? 'font-semibold text-accent' : 'text-quiet'}`
              }
            >
              <Icon screen={screen} />
              {t.nav[screen]}
            </NavLink>
          ))}
        </nav>
      )}
    </>
  )
}

function Icon(props: { screen: Screen }) {
  return (
    <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
      <path d={ICONS[props.screen]} />
    </svg>
  )
}

export function ThemeIcon() {
  return (
    <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true">
      <circle cx="10" cy="10" r="7.500" fill="none" stroke="currentColor" strokeWidth="1.8" />
      <path d="M10 2.500a7.500 7.500 0 0 1 0 15Z" fill="currentColor" />
    </svg>
  )
}

export function useFlipTheme() {
  const { reload } = useSignedIn()
  return async () => {
    const theme = currentTheme() === 'dark' ? 'light' : 'dark'
    applyTheme(theme)
    await patch('/me', { theme }).then(reload, () => {})
  }
}

const TABLE = /\.(csv|tsv|txt|xls|xlsx|xlsm)$/i
/** Reports, and tables with readings from home. Systems have several names for the type of a CSV file. */
export const UPLOAD_FILES = [
  'application/pdf', 'image/jpeg', 'image/png', 'image/webp', '.pdf',
  '.csv', '.tsv', '.txt', '.xls', '.xlsx', '.xlsm',
  'text/csv', 'text/comma-separated-values', 'application/csv', 'text/plain', 'application/vnd.ms-excel',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
].join(',')

/** Reports are read right away. Tables open the import of a home-reading series. */
export function useSendFiles(personId: string) {
  const { send, addTables } = useUploads()
  const navigate = useNavigate()
  return (files: File[]) => {
    const isTable = (one: File) => TABLE.test(one.name) || /csv|excel|spreadsheet|comma-separated/.test(one.type)
    const tables = files.filter(isTable)
    send(personId, files.filter((one) => !isTable(one)))
    if (files.length) navigate(`/p/${personId}/reports`)
    if (tables.length)
      void addTables(personId, tables).then((kind) => { if (kind) navigate(`/p/${personId}/results/${kind}`) })
  }
}

function UploadButton(props: { person: Person }) {
  const { t } = useWords()
  const send = useSendFiles(props.person.id)
  const input = useRef<HTMLInputElement>(null)
  return (
    <>
      <button
        type="button"
        onClick={() => input.current?.click()}
        aria-label={t.reports.upload}
        className="inline-flex min-h-11 shrink-0 items-center rounded-md border border-accent px-4 font-medium text-accent max-sm:px-3"
      >
        <span className="max-lg:hidden">{t.reports.upload}</span>
        <span className="max-sm:hidden lg:hidden">{t.reports.uploadShort}</span>
        <svg width="18" height="18" viewBox="0 0 20 20" aria-hidden="true" className="sm:hidden">
          <path d="M10 14V4M5.500 8 10 3.500 14.500 8M3.500 17h13" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>
      <input
        ref={input}
        type="file"
        multiple
        accept={UPLOAD_FILES}
        hidden
        data-testid="upload"
        onChange={(event) => {
          send([...(event.target.files ?? [])])
          event.target.value = ''
        }}
      />
    </>
  )
}

function TopLink(props: { to: string; name: string }) {
  return (
    <NavLink
      to={props.to}
      className={({ isActive }) =>
        `flex min-h-11 items-center ${isActive ? 'font-semibold text-text shadow-[inset_0_-2px_var(--ac)]' : 'hover:text-text'}`
      }
    >
      {props.name}
    </NavLink>
  )
}

/** Changes the person, and signs out. Without a person it is there as well, named after the account. */
function PersonMenu(props: { person?: Person; leaving: boolean; signOut: () => void }) {
  const { t } = useWords()
  const { me, people } = useSignedIn()
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const screen = pathname.match(/^\/p\/[^/]+\/(\w+)/)?.[1] ?? 'overview'
  const item =
    'flex min-h-12 cursor-pointer items-center gap-3 rounded-md px-3 py-1.5 outline-none data-highlighted:bg-surface'
  return (
    <Menu.Root>
      <Menu.Trigger
        aria-label={props.person ? t.nav.person(withAge(props.person)) : t.nav.signedInAs(me.name)}
        className="flex min-h-11 min-w-0 items-center gap-2 rounded-md border border-line px-3.5"
      >
        <span className="truncate">{props.person ? withAge(props.person) : me.name}</span>
        <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true" className="shrink-0">
          <path d="M1.500 3 5 6.500 8.500 3" fill="none" stroke="currentColor" strokeWidth="1.600" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Positioner align="end" sideOffset={6} className="z-10">
          <Menu.Popup className="max-h-[70dvh] w-[min(320px,calc(100vw-32px))] overflow-y-auto rounded-lg border border-line bg-bg p-1.5 shadow-xl outline-none">
            <Menu.RadioGroup
              value={props.person?.id ?? ''}
              onValueChange={(id: string) => navigate(`/p/${id}/${screen}`)}
            >
              {people.map((one) => (
                <Menu.RadioItem key={one.id} value={one.id} closeOnClick className={item}>
                  <span className="min-w-0 flex-1 break-words">
                    {withAge(one)}
                    <span className="block text-[13px] text-quiet">
                      {one.role === 'owner' ? t.nav.mine : t.nav.sharedBy(one.owner)}
                    </span>
                  </span>
                  <Menu.RadioItemIndicator className="text-accent">
                    <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
                      <path d="M3 8.500 6.500 12 13 4.500" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                  </Menu.RadioItemIndicator>
                </Menu.RadioItem>
              ))}
            </Menu.RadioGroup>
            {people.length > 0 && <Menu.Separator className="my-1.5 h-px bg-line" />}
            <Menu.Item className={`${item} text-accent`} onClick={() => navigate('/welcome')}>
              {t.nav.addPerson}
            </Menu.Item>
            <Menu.Separator className="my-1.5 h-px bg-line" />
            <Menu.Item className={item} disabled={props.leaving} onClick={props.signOut}>
              <span className="min-w-0 flex-1 break-words">
                {t.account.signOut}
                <span className="block text-[13px] text-quiet">{t.nav.signedInAs(me.name)}</span>
              </span>
            </Menu.Item>
          </Menu.Popup>
        </Menu.Positioner>
      </Menu.Portal>
    </Menu.Root>
  )
}
