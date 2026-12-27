import { Menu } from '@base-ui/react/menu'
import { useCallback, useEffect, useState } from 'react'
import { get, post, put, remove } from '../api'
import { useWords } from '../i18n'
import type { Texts } from '../texts.en'
import {
  Button, CopyLink, FormDialog, Message, Modal, Notice, onSubmit, Row, Section, TextField, useAction,
} from '../ui'
import { SettingsTitle } from './settings-title'

type Account = {
  id: string
  name: string
  is_admin: boolean
  blocked: boolean
  own: boolean
  last_sign_in_at: string | null
}
type Invitation = { id: string; name: string; is_admin: boolean; expires_at: string }
type NewLink = { token: string; days: number }

export function UsersPage() {
  const { t, dateTime } = useWords()
  const [data, setData] = useState<{ accounts: Account[]; invitations: Invitation[] } | null>(null)
  const [link, setLink] = useState<(NewLink & { name: string }) | null>(null)
  const [deleting, setDeleting] = useState<Account | null>(null)
  const { busy, error, setError, run } = useAction()
  const load = useCallback(
    async () => setData(await get<NonNullable<typeof data>>('/admin/accounts')),
    [],
  )
  useEffect(() => {
    void run(load)
    // Only once, when the page opens.
  }, [load])

  const change = (action: () => Promise<unknown>) =>
    run(async () => {
      await action()
      await load()
    })
  const showLink = (name: string, action: () => Promise<NewLink>) =>
    change(async () => setLink({ ...(await action()), name }))

  return (
    <>
      <SettingsTitle title={t.settings.users} intro={t.users.intro} />
      <Notice>{t.users.note}</Notice>
      <ul className="mt-3">
        {data?.accounts.map((one) => {
          const path = `/admin/accounts/${one.id}`
          const seen = one.last_sign_in_at
            ? t.users.lastSignIn(dateTime(one.last_sign_in_at))
            : t.users.never
          return (
            <Row
              key={one.id}
              title={one.own ? t.users.you(one.name) : one.name}
              detail={one.blocked ? `${t.users.blocked}. ${seen}` : seen}
            >
              <select
                aria-label={t.users.roleOf(one.name)}
                className="field max-w-[140px] disabled:opacity-60"
                value={one.is_admin ? 'admin' : 'user'}
                disabled={one.own || busy}
                onChange={(event) => change(() => put(`${path}/role`, { role: event.target.value }))}
              >
                <option value="user">{t.users.user}</option>
                <option value="admin">{t.users.admin}</option>
              </select>
              {!one.own && (
                <Actions
                  account={one}
                  onReset={() => showLink(one.name, () => post<NewLink>(`${path}/reset`))}
                  onBlock={() => change(() => put(`${path}/blocked`, { blocked: !one.blocked }))}
                  onDelete={() => {
                    setError(null)
                    setDeleting(one)
                  }}
                />
              )}
            </Row>
          )
        })}
      </ul>
      {!deleting && <Message text={error} />}

      <Invite onCreate={(name) => showLink(name, () => post<NewLink>('/admin/invitations', { name }))} busy={busy} />

      {data && data.invitations.length > 0 && (
        <Section title={t.users.invitations}>
          <ul>
            {data.invitations.map((one) => (
              <Row key={one.id} title={one.name} detail={t.users.validUntil(dateTime(one.expires_at))}>
                <Button
                  look="link"
                  disabled={busy}
                  aria-label={t.users.withdrawFor(one.name)}
                  onClick={() => change(() => remove(`/admin/invitations/${one.id}`))}
                >
                  {t.users.withdraw}
                </Button>
              </Row>
            ))}
          </ul>
        </Section>
      )}

      {link && (
        <Modal
          open
          onClose={() => setLink(null)}
          title={t.users.linkTitle(link.name)}
          text={t.users.linkText(link.days)}
        >
          <CopyLink link={`${location.origin}/link#${link.token}`} />
          <div className="mt-4 flex justify-end">
            <Button onClick={() => setLink(null)}>{t.common.close}</Button>
          </div>
        </Modal>
      )}
      {deleting && (
        <FormDialog
          open
          danger
          onClose={() => {
            setDeleting(null)
            setError(null)
          }}
          title={t.users.deleteTitle(deleting.name)}
          text={t.users.deleteText}
          button={t.users.delete}
          busy={busy}
          error={error}
          onSubmit={async () => {
            if (await change(() => remove(`/admin/accounts/${deleting.id}`))) setDeleting(null)
          }}
        />
      )}
    </>
  )
}

function Actions(props: {
  account: Account
  onReset: () => void
  onBlock: () => void
  onDelete: () => void
}) {
  const { t } = useWords()
  const item =
    'flex min-h-11 cursor-pointer items-center rounded-md px-3 outline-none data-highlighted:bg-surface'
  return (
    <Menu.Root>
      <Menu.Trigger
        aria-label={t.users.actions(props.account.name)}
        className="inline-flex min-h-11 items-center font-medium text-accent"
      >
        {t.users.actionsShort}
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Positioner align="end" sideOffset={6} className="z-10">
          <Menu.Popup className="min-w-[220px] rounded-lg border border-line bg-bg p-1.5 shadow-xl outline-none">
            {!props.account.blocked && (
              <Menu.Item className={item} onClick={props.onReset}>
                {t.users.reset}
              </Menu.Item>
            )}
            <Menu.Item className={item} onClick={props.onBlock}>
              {props.account.blocked ? t.users.unblock : t.users.block}
            </Menu.Item>
            <Menu.Item className={`${item} text-bad`} onClick={props.onDelete}>
              {t.users.delete}
            </Menu.Item>
          </Menu.Popup>
        </Menu.Positioner>
      </Menu.Portal>
    </Menu.Root>
  )
}

function Invite(props: { onCreate: (name: string) => Promise<boolean>; busy: boolean }) {
  const { t } = useWords()
  const [name, setName] = useState('')
  const send = async () => {
    if (await props.onCreate(name.trim())) setName('')
  }
  return (
    <Section title={t.users.invite}>
      <form onSubmit={onSubmit(send)} className="flex flex-wrap items-end gap-3">
        <TextField
          className="flex-[1_1_220px]"
          label={t.signIn.name}
          required
          maxLength={60}
          autoComplete="off"
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
        <Button type="submit" look="primary" disabled={props.busy}>
          {t.users.inviteButton}
        </Button>
      </form>
    </Section>
  )
}

type Entry = {
  id: number
  at: string
  actor: string | null
  action: keyof Texts['activity']['actions']
  target: string | null
}

export function ActivityPage() {
  const { t, dateTime } = useWords()
  const [entries, setEntries] = useState<Entry[]>([])
  const [more, setMore] = useState(false)
  const { busy, error, run } = useAction()
  const load = useCallback(async (before?: number) => {
    const page = await get<{ entries: Entry[]; more: boolean }>(
      `/admin/activity${before ? `?before=${before}` : ''}`,
    )
    setEntries((shown) => (before ? [...shown, ...page.entries] : page.entries))
    setMore(page.more)
  }, [])
  useEffect(() => {
    void run(() => load())
    // Only once, when the page opens.
  }, [load])
  function sentence({ action, actor, target }: Entry) {
    const text = t.activity.actions[action]?.(target ?? '') ?? action
    // Nobody is signed in when a sign-in fails, so nobody can be named.
    return action === 'sign_in_failed' ? text : `${actor ?? t.activity.server} ${text}`
  }
  return (
    <>
      <SettingsTitle title={t.settings.activity} intro={t.activity.intro} />
      <ul>
        {entries.map((one) => (
          <Row key={one.id} title={sentence(one)} detail={dateTime(one.at)} />
        ))}
      </ul>
      <Message text={error} />
      {more && (
        <Button className="mt-4" disabled={busy} onClick={() => run(() => load(entries.at(-1)?.id))}>
          {t.common.more}
        </Button>
      )}
    </>
  )
}
