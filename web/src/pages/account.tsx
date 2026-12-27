import { useCallback, useEffect, useState } from 'react'
import { get, type Me, patch, post, remove } from '../api'
import { useWords } from '../i18n'
import { useSignedIn } from '../session'
import {
  Button, FormDialog, Message, onSubmit, Row, Section, SelectField, TextField, useAction,
} from '../ui'
import { useNewPassword } from './entry'
import { SettingsTitle } from './settings-title'

type Device = { id: string; device: string; last_used_at: string; current: boolean }

export function AccountPage() {
  const { t, date } = useWords()
  const { me, reload } = useSignedIn()
  const [name, setName] = useState(me.name)
  const [saved, setSaved] = useState(false)
  const [changing, setChanging] = useState(false)
  const [changed, setChanged] = useState(false)
  const { busy, error, run } = useAction()

  async function save(changes: Partial<Me>) {
    setSaved(false)
    const done = await run(async () => {
      await patch('/me', changes)
      await reload()
    })
    setSaved(done)
  }

  return (
    <>
      <SettingsTitle title={t.settings.account} intro={t.account.intro} />
      <form onSubmit={onSubmit(() => save({ name }))} className="flex flex-wrap items-start gap-3.5">
        <TextField
          className="flex-[1_1_240px]"
          label={t.account.name}
          help={t.account.nameHelp}
          autoComplete="username"
          maxLength={60}
          required
          value={name}
          onChange={(event) => {
            setName(event.target.value)
            setSaved(false)
          }}
        />
        <Button type="submit" className="mt-6" disabled={busy || name.trim() === me.name}>
          {t.common.save}
        </Button>
      </form>
      <div className="mt-3.5 grid gap-3.5 sm:grid-cols-2">
        <SelectField
          label={t.account.language}
          value={me.language ?? 'auto'}
          onPick={(value) => save({ language: value === 'auto' ? null : value })}
          options={[['auto', t.account.asBrowser], ['de', 'Deutsch'], ['en', 'English']]}
        />
        <SelectField
          label={t.account.theme}
          value={me.theme ?? 'auto'}
          onPick={(value) => save({ theme: value === 'auto' ? null : value })}
          options={[['auto', t.account.asDevice], ['dark', t.account.dark], ['light', t.account.light]]}
        />
      </div>
      <div className="mt-2 min-h-6">
        <Message text={error} />
        <Message good text={saved ? t.common.saved : null} />
      </div>

      <Section title={t.account.signingIn}>
        <ul>
          <Row title={t.account.password} detail={t.account.lastChanged(date(me.password_changed_at))}>
            <Button onClick={() => setChanging(true)}>{t.account.change}</Button>
          </Row>
        </ul>
        <Message good text={changed ? t.account.changed : null} />
        {changing && (
          <ChangePassword
            onClose={(done) => {
              setChanging(false)
              setChanged(done)
            }}
          />
        )}
      </Section>
      <Devices key={me.password_changed_at} />
    </>
  )
}

function ChangePassword(props: { onClose: (done: boolean) => void }) {
  const { t } = useWords()
  const { me, reload } = useSignedIn()
  const [current, setCurrent] = useState('')
  const next = useNewPassword()
  const { busy, error, run } = useAction()
  async function send() {
    if (!next.check()) return
    const done = await run(() => post('/me/password', { current, new: next.password }))
    if (!done) return
    await reload()
    props.onClose(true)
  }
  return (
    <FormDialog
      open
      onClose={() => props.onClose(false)}
      title={t.account.change}
      text={t.account.changeHelp}
      button={t.common.save}
      busy={busy}
      error={error}
      onSubmit={send}
    >
      <input type="text" autoComplete="username" value={me.name} readOnly hidden />
      <TextField
        label={t.account.current}
        type="password"
        autoComplete="current-password"
        required
        value={current}
        onChange={(event) => setCurrent(event.target.value)}
      />
      {next.fields}
    </FormDialog>
  )
}

function Devices() {
  const { t, dateTime } = useWords()
  const { signedOut } = useSignedIn()
  const [devices, setDevices] = useState<Device[]>([])
  const { busy, error, run } = useAction()
  const load = useCallback(async () => setDevices(await get<Device[]>('/me/devices')), [])
  useEffect(() => {
    void run(load)
    // Only once, when the page opens.
  }, [load])
  return (
    <Section title={t.account.devices}>
      <ul>
        {devices.map((one) => {
          const name = one.device || t.account.unknownDevice
          return (
            <Row
              key={one.id}
              title={name}
              detail={one.current ? t.account.thisDevice : t.account.lastUsed(dateTime(one.last_used_at))}
            >
              <Button
                look="link"
                disabled={busy}
                aria-label={t.account.signOutDevice(name)}
                onClick={() =>
                  run(async () => {
                    if (one.current) {
                      await post('/sign-out')
                      signedOut()
                    } else {
                      await remove(`/me/devices/${one.id}`)
                      await load()
                    }
                  })
                }
              >
                {t.account.signOut}
              </Button>
            </Row>
          )
        })}
      </ul>
      <Message text={error} />
    </Section>
  )
}
