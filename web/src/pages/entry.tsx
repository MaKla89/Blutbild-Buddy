import { type ReactNode, useEffect, useState } from 'react'
import { useNavigate } from 'react-router'
import { post } from '../api'
import { useWords } from '../i18n'
import { useSession } from '../session'
import { Button, Message, Notice, onSubmit, PageTitle, TextField, useAction } from '../ui'

function EntryPage(props: { title: string; intro?: string; children?: ReactNode }) {
  return (
    <main className="mx-auto grid min-h-dvh w-full max-w-[420px] content-center gap-5 px-5 py-10">
      <p className="text-lg font-semibold tracking-tight">
        Blutbild<span className="text-accent">-</span>Buddy
      </p>
      <PageTitle>{props.title}</PageTitle>
      {props.intro && <p className="text-quiet">{props.intro}</p>}
      {props.children}
    </main>
  )
}

/** Two equal entries, checked before anything is sent. */
export function useNewPassword() {
  const { t } = useWords()
  const [password, setPassword] = useState('')
  const [again, setAgain] = useState('')
  const [checked, setChecked] = useState(false)
  const problem =
    password.length < 12
      ? t.errors.password_short
      : password !== again
        ? t.password.different
        : null
  return {
    password,
    /** True if it can be sent. Shows the problem otherwise. */
    check() {
      setChecked(true)
      return problem === null
    },
    fields: (
      <>
        <TextField
          label={t.password.new}
          help={t.password.help}
          error={checked && password.length < 12 ? t.errors.password_short : undefined}
          type="password"
          autoComplete="new-password"
          required
          value={password}
          onChange={(event) => setPassword(event.target.value)}
        />
        <TextField
          label={t.password.repeat}
          error={
            checked && password.length >= 12 && password !== again ? t.password.different : undefined
          }
          type="password"
          autoComplete="new-password"
          required
          value={again}
          onChange={(event) => setAgain(event.target.value)}
        />
      </>
    ),
  }
}

export function SignInPage() {
  const { t } = useWords()
  const { state, reload } = useSession()
  const [name, setName] = useState('')
  const [password, setPassword] = useState('')
  const { busy, error, run } = useAction()
  const send = () =>
    run(async () => {
      await post('/sign-in', { name, password })
      await reload()
    })
  return (
    <EntryPage title={t.signIn.title}>
      {state.kind === 'signed-out' && state.restored && (
        <Notice><p role="status">{t.backup.restored}</p></Notice>
      )}
      <form onSubmit={onSubmit(send)} className="grid gap-3.5">
        <TextField
          label={t.signIn.name}
          autoComplete="username"
          autoCapitalize="none"
          required
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
        <TextField
          label={t.signIn.password}
          type="password"
          autoComplete="current-password"
          required
          value={password}
          onChange={(event) => setPassword(event.target.value)}
        />
        <Message text={error} />
        <Button type="submit" look="primary" disabled={busy} className="justify-center">
          {t.signIn.button}
        </Button>
      </form>
      <p className="text-[13px] text-quiet">{t.signIn.help}</p>
    </EntryPage>
  )
}

export function SetupPage() {
  const { t } = useWords()
  const { reload } = useSession()
  const [code, setCode] = useState('')
  const [name, setName] = useState('')
  const next = useNewPassword()
  const { busy, error, run } = useAction()
  const send = () =>
    next.check() &&
    run(async () => {
      await post('/setup', { code, name, password: next.password })
      await reload()
    })
  return (
    <EntryPage title={t.setup.title} intro={t.setup.intro}>
      <form onSubmit={onSubmit(send)} className="grid gap-3.5">
        <TextField
          label={t.setup.code}
          help={t.setup.codeHelp}
          autoComplete="off"
          autoCapitalize="characters"
          spellCheck={false}
          required
          value={code}
          onChange={(event) => setCode(event.target.value)}
        />
        <TextField
          label={t.signIn.name}
          autoComplete="username"
          maxLength={60}
          required
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
        {next.fields}
        <Message text={error} />
        <Button type="submit" look="primary" disabled={busy} className="justify-center">
          {t.setup.button}
        </Button>
      </form>
    </EntryPage>
  )
}

type Found = { kind: 'invite' | 'reset'; name: string }

export function LinkPage() {
  const { t } = useWords()
  const { reload } = useSession()
  const navigate = useNavigate()
  // The part after # never reaches the server, a proxy or their logs.
  const [token] = useState(() => location.hash.slice(1))
  const [found, setFound] = useState<Found | null | undefined>()
  const next = useNewPassword()
  const { busy, error, run } = useAction()

  useEffect(() => {
    let current = true
    post<Found>('/links/check', { token }).then(
      (answer) => current && setFound(answer),
      () => current && setFound(null),
    )
    return () => {
      current = false
    }
  }, [token])

  if (found === undefined) return <p className="p-8 text-quiet">{t.common.loading}</p>
  if (found === null)
    return (
      <EntryPage title={t.link.invalidTitle} intro={t.link.invalid}>
        <div>
          <Button onClick={() => navigate('/')}>{t.link.toSignIn}</Button>
        </div>
      </EntryPage>
    )
  const invite = found.kind === 'invite'
  const send = () =>
    next.check() &&
    run(async () => {
      await post('/links/use', { token, password: next.password })
      await reload()
      navigate('/', { replace: true })
    })
  return (
    <EntryPage
      title={invite ? t.link.invite(found.name) : t.link.reset(found.name)}
      intro={invite ? t.link.inviteIntro : t.link.resetIntro}
    >
      <form onSubmit={onSubmit(send)} className="grid gap-3.5">
        {/* Lets password managers save the right name. */}
        <input type="text" autoComplete="username" value={found.name} readOnly hidden />
        {next.fields}
        <Message text={error} />
        <Button type="submit" look="primary" disabled={busy} className="justify-center">
          {t.link.button}
        </Button>
      </form>
    </EntryPage>
  )
}
