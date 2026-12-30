import type { ReactNode } from 'react'
import { Link, Navigate, NavLink, Route, Routes, useLocation } from 'react-router'
import { post } from '../api'
import { useWords } from '../i18n'
import { SCROLL } from '../scroll'
import { useSignedIn } from '../session'
import { ThemeIcon, useFlipTheme } from '../Shell'
import { Message, Notice, PageTitle, useAction } from '../ui'
import { AboutPage } from './about'
import { AccountPage } from './account'
import { ActivityPage, UsersPage } from './admin'
import { BackupPage } from './backup'
import { KnowledgePage } from './knowledge'
import { ModelPage } from './model'
import { PeoplePage } from './people'
import { TasksPage } from './tasks'

/** Browsers also count this computer itself as safe, without HTTPS. */
const encrypted = window.isSecureContext

export function SettingsPages() {
  const { t } = useWords()
  const { me } = useSignedIn()
  const flipTheme = useFlipTheme()
  const { pathname } = useLocation()
  const open = pathname.replace(/\/$/, '') !== '/settings'
  return (
    <div className="flex flex-wrap items-start gap-x-14 gap-y-7">
      <nav aria-label={t.nav.settings} className={`min-w-0 flex-[1_1_220px] ${open ? 'max-lg:hidden' : ''}`}>
        <p className="mb-4 px-3 text-xl font-semibold tracking-tight max-lg:sr-only">
          {t.settings.title}
        </p>
        <Group title={t.settings.yours}>
          <Item to="account">{t.settings.account}</Item>
          <Item to="people">{t.settings.people}</Item>
          <Item to="about">{t.settings.about}</Item>
          {/* A phone has no room for this in the bar at the top. */}
          <button type="button" onClick={flipTheme} className="flex min-h-11 w-full items-center gap-2.5 rounded-md px-3 text-left hover:bg-surface md:hidden">
            <ThemeIcon />
            {t.nav.theme}
          </button>
          <SignOut />
        </Group>
        {me.is_admin && (
          <Group title={t.settings.administration} note={t.settings.adminOnly}>
            <Item to="users">{t.settings.users}</Item>
            <Item to="model">{t.settings.model}</Item>
            <Item to="knowledge">{t.settings.knowledge}</Item>
            <Item to="tasks">{t.settings.tasks}</Item>
            <Item to="backup">{t.settings.backup}</Item>
            <Item to="activity">{t.settings.activity}</Item>
          </Group>
        )}
      </nav>
      <div className={`min-w-0 max-w-[860px] flex-[999_1_min(560px,100%)] ${open ? '' : 'max-lg:order-first'}`}>
        {open && (
          <Link to="/settings" state={SCROLL.back} className="mb-2 inline-flex min-h-11 items-center font-medium text-accent lg:hidden">
            {t.common.back}
          </Link>
        )}
        {me.is_admin && !encrypted && <Notice className="mb-5">{t.settings.noHttps}</Notice>}
        <Routes>
          <Route path="account" element={<AccountPage />} />
          <Route path="people/:personId?" element={<PeoplePage />} />
          <Route path="about" element={<AboutPage />} />
          {me.is_admin && <Route path="users" element={<UsersPage />} />}
          {me.is_admin && <Route path="model" element={<ModelPage />} />}
          {me.is_admin && <Route path="knowledge/:kind?/:entryId?" element={<KnowledgePage />} />}
          {me.is_admin && <Route path="tasks" element={<TasksPage />} />}
          {me.is_admin && <Route path="backup" element={<BackupPage />} />}
          {me.is_admin && <Route path="activity" element={<ActivityPage />} />}
          <Route index element={<Start />} />
          <Route path="*" element={<Navigate replace to="/settings" />} />
        </Routes>
      </div>
    </div>
  )
}

function SignOut() {
  const { t } = useWords()
  const { signedOut } = useSignedIn()
  const { busy, error, run } = useAction()
  return (
    <>
      <button type="button" disabled={busy} onClick={() => run(async () => { await post('/sign-out'); signedOut() })} className="flex min-h-11 w-full items-center rounded-md px-3 text-left hover:bg-surface">
        {t.account.signOut}
      </button>
      <Message text={error} />
    </>
  )
}

/** On a phone the list of parts is a page of its own. A large screen opens the first part. */
function Start() {
  const { t } = useWords()
  if (matchMedia('(min-width: 64rem)').matches) return <Navigate replace to="/settings/account" />
  return <PageTitle>{t.settings.title}</PageTitle>
}

function Group(props: { title: string; note?: string; children: ReactNode }) {
  return (
    <div className="mb-5">
      <h2 className="mb-1.5 px-3 text-[13px] font-medium text-quiet">{props.title}</h2>
      {props.children}
      {props.note && <p className="mt-2 px-3 text-[13px] text-quiet">{props.note}</p>}
    </div>
  )
}

function Item(props: { to: string; children: ReactNode }) {
  return (
    <NavLink
      to={`/settings/${props.to}`}
      className={({ isActive }) =>
        `flex min-h-11 items-center rounded-md px-3 hover:bg-surface ${isActive ? 'bg-surface font-semibold' : ''}`
      }
    >
      {props.children}
    </NavLink>
  )
}

