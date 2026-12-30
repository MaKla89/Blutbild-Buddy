import { useEffect, useRef, useState } from 'react'
import { get, post, Refusal, remove } from '../api'
import { useLoad } from '../data'
import { reason, useWords } from '../i18n'
import { useSession } from '../session'
import { Button, FormDialog, Message, Notice, Row, TextField, useAction } from '../ui'
import { SettingsTitle } from './settings-title'

type Backup = {
  name: string
  size: number
  created: string
  kind: 'backup' | 'before-restore' | 'before-upgrade' | 'uploaded'
  reports: boolean
  usable: boolean
}
type Job = { kind: 'backup' | 'restore'; state: 'running' | 'done' | 'failed'; error: string | null }
type Data = { backups: Backup[]; job: Job | null }
type Asked = { what: 'download' | 'restore' | 'delete'; file: Backup }

const PATH = '/admin/backups'
const EVERY = 2_000
const pathOf = (file: Backup) => `${PATH}/${encodeURIComponent(file.name)}`

export function BackupPage() {
  const { t, dateTime, number, problem } = useWords()
  const b = t.backup
  const { signedOut } = useSession()
  const { data, error: loading, reload, setData } = useLoad<Data>(PATH)
  const [asked, setAsked] = useState<Asked | null>(null)
  const [password, setPassword] = useState('')
  const [restoring, setRestoring] = useState(false)
  const [done, setDone] = useState<string | null>(null)
  const [sending, setSending] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  const { busy, error, setError, run } = useAction()
  const job = data?.job
  const saving = job?.kind === 'backup' && job.state === 'running'

  useEffect(() => {
    if (!saving) return
    const timer = setInterval(() => document.visibilityState === 'visible' && void reload(), EVERY)
    return () => clearInterval(timer)
  }, [saving, reload])

  const ask = (what: Asked['what'], file: Backup) => {
    setPassword('')
    setError(null)
    setDone(null)
    setAsked({ what, file })
  }
  const save = () => run(async () => {
    setDone(null)
    await post(PATH)
    await reload()
  })
  const add = (file: File) => run(async () => {
    setDone(null)
    setSending(true)
    try {
      await post(`${PATH}/upload`, file)
      await reload()
      setDone(b.added)
    } finally {
      setSending(false)
    }
  })

  /** The server answers nobody until it is finished. Then every sign-in has ended. */
  async function follow() {
    setRestoring(true)
    for (;;) {
      await new Promise((next) => setTimeout(next, EVERY))
      try {
        const now = await get<Data>(PATH)
        if (now.job?.state === 'running') continue
        setData(now)
        return setRestoring(false)
      } catch (caught) {
        if (caught instanceof Refusal && caught.code === 'signed_out') return signedOut(true)
      }
    }
  }

  const confirm = ({ what, file }: Asked) => run(async () => {
    if (what === 'delete') {
      await remove(pathOf(file))
      await reload()
    } else if (what === 'download') {
      const { ticket } = await post<{ ticket: string }>(`${pathOf(file)}/download`, { password })
      const link = document.createElement('a')
      link.href = `/api${pathOf(file)}/file?ticket=${ticket}`
      link.download = file.name
      link.click()
    } else {
      await post(`${pathOf(file)}/restore`, { password })
      void follow()
    }
    setAsked(null)
  })

  if (restoring)
    return (
      <>
        <SettingsTitle title={t.settings.backup} intro={b.intro} />
        <Notice><p role="status">{b.restoring}</p></Notice>
      </>
    )
  return (
    <>
      <SettingsTitle title={t.settings.backup} intro={b.intro} />
      <Notice>{b.note}</Notice>
      <div className="mt-5 flex flex-wrap items-center gap-x-6 gap-y-2">
        <Button look="primary" disabled={busy || saving} onClick={save}>{b.save}</Button>
        <Button look="link" disabled={busy || saving} onClick={() => input.current?.click()}>{b.add}</Button>
      </div>
      <input
        ref={input}
        type="file"
        hidden
        accept=".zip,application/zip"
        data-testid="backup"
        onChange={(event) => {
          const file = event.target.files?.[0]
          event.target.value = ''
          if (file) void add(file)
        }}
      />
      <div className="mt-2.5">
        <Message good text={saving ? b.saving : sending ? b.sending : done} />
        {!asked && <Message text={error ?? (loading ? problem(loading) : null)} />}
        {job?.state === 'failed' && (
          <Message text={`${b.failed[job.kind]} ${reason(t, job.error ?? '')}`} />
        )}
      </div>
      {data && !data.backups.length && !saving && <p className="mt-3 text-quiet">{b.empty}</p>}
      <ul className="mt-3">
        {data?.backups.map((one) => {
          const when = dateTime(one.created)
          const size = `${number(Math.max(0.1, Math.round(one.size / 1e5) / 10))} MB`
          return (
            <Row
              key={one.name}
              title={one.usable ? when : one.name}
              detail={[
                one.usable ? b.kinds[one.kind] : b.unusable, size,
                one.usable && !one.reports ? b.noReports : '',
              ].filter(Boolean).join(' · ')}
            >
              {one.usable && (
                <>
                  <Button look="link" disabled={busy} aria-label={b.of(b.download, when)} onClick={() => ask('download', one)}>{b.download}</Button>
                  <Button look="link" disabled={busy || saving} aria-label={b.of(b.restore, when)} onClick={() => ask('restore', one)}>{b.restore}</Button>
                </>
              )}
              <Button look="remove" disabled={busy || saving} aria-label={b.of(b.delete, one.usable ? when : one.name)} onClick={() => ask('delete', one)}>{b.delete}</Button>
            </Row>
          )
        })}
      </ul>
      {asked && (
        <FormDialog
          open
          danger={asked.what !== 'download'}
          onClose={() => {
            setAsked(null)
            setError(null)
          }}
          title={b.ask[asked.what](asked.file.usable ? dateTime(asked.file.created) : asked.file.name)}
          text={b.explain[asked.what]}
          button={b[asked.what]}
          busy={busy}
          error={error}
          onSubmit={() => confirm(asked)}
        >
          {asked.what === 'restore' && <p className="text-quiet">{b.signInAgain}</p>}
          {asked.what !== 'delete' && (
            <TextField
              label={b.password}
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(event) => setPassword(event.target.value)}
            />
          )}
        </FormDialog>
      )}
    </>
  )
}
