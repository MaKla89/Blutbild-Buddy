import { useState } from 'react'
import { Link, Navigate, useParams } from 'react-router'
import { patch, type Person, post, remove, type Sex } from '../api'
import { type Language, useWords } from '../i18n'
import { lastPerson, useSignedIn } from '../session'
import {
  Button, Field, FormDialog, Message, Notice, onSubmit, Row, Section, SelectField, TextField,
  useAction,
} from '../ui'
import { SettingsTitle } from './settings-title'

export type Profile = Pick<
  Person,
  'name' | 'birth_date' | 'sex' | 'height_cm' | 'context'
>

/** Accepts a comma and a point. `undefined` means that it is not a number. */
export function readNumber(text: string): number | null | undefined {
  const clean = text.trim().replace(',', '.').replace(/^[−–]/, '-')
  if (!clean) return null
  return /^-?\d+(\.\d+)?$/.test(clean) ? Number(clean) : undefined
}
const readSize = (text: string) => {
  const value = readNumber(text)
  return typeof value === 'number' && value < 0 ? undefined : value
}

const showNumber = (value: number | null, language: Language) =>
  value === null ? '' : value.toLocaleString(language, { useGrouping: false })

export function ProfileForm(props: {
  person?: Person
  button: string
  save: (profile: Partial<Profile>) => Promise<void>
}) {
  const { t, language } = useWords()
  const { person } = props
  const [name, setName] = useState(person?.name ?? '')
  const [birthDate, setBirthDate] = useState(person?.birth_date ?? '')
  const [sex, setSex] = useState<Sex | ''>(person?.sex ?? '')
  const [height, setHeight] = useState(showNumber(person?.height_cm ?? null, language))
  const [context, setContext] = useState(person?.context ?? '')
  const [saved, setSaved] = useState(false)
  const { busy, error, run } = useAction()

  const heightNumber = readSize(height)
  const wrong = (value: unknown) => (value === undefined ? t.people.numberWrong : undefined)

  async function send() {
    if (heightNumber === undefined) return
    const profile: Profile = {
      name: name.trim(), birth_date: birthDate || null, sex: sex || null,
      height_cm: heightNumber, context: context.trim(),
    }
    // Send only what changed, so that two people can edit different fields.
    const changes = Object.fromEntries(
      Object.entries(profile).filter(
        ([field, value]) => !person || value !== person[field as keyof Profile],
      ),
    )
    setSaved(false)
    setSaved(await run(() => props.save(changes)))
  }

  return (
    <form onSubmit={onSubmit(send)} onChange={() => setSaved(false)}>
      <div className="grid gap-x-4 gap-y-3.5 sm:grid-cols-2">
        <TextField label={t.people.name} required maxLength={80} autoComplete="off" value={name}
          onChange={(event) => setName(event.target.value)} />
        <TextField label={t.people.birthDate} type="date" min="1880-01-01"
          max={new Date().toLocaleDateString('sv')} value={birthDate}
          onChange={(event) => setBirthDate(event.target.value)} />
        <SelectField<Sex | ''>
          className="sm:col-span-2"
          label={t.people.sex}
          value={sex}
          onPick={setSex}
          options={[
            ['', t.people.notGiven], ['female', t.people.sexes.female],
            ['male', t.people.sexes.male], ['diverse', t.people.sexes.diverse],
          ]}
        />
        <TextField label={t.people.height} inputMode="decimal" autoComplete="off" value={height}
          error={wrong(heightNumber)} onChange={(event) => setHeight(event.target.value)} />
        <Field label={t.people.context} help={t.people.contextHelp} className="sm:col-span-2">
          {(link) => (
            <textarea {...link} rows={3} maxLength={4000} value={context} className="field py-2.5"
              onChange={(event) => setContext(event.target.value)} />
          )}
        </Field>
      </div>
      <ElsewhereLinks person={person} />
      <div className="mt-4 flex flex-wrap items-center gap-4">
        <Button type="submit" look="primary" disabled={busy}>
          {props.button}
        </Button>
        <Message text={error} />
        <Message good text={saved && person ? t.common.saved : null} />
      </div>
    </form>
  )
}

/** What belongs to the person, but changes over time and is entered under the results. */
function ElsewhereLinks(props: { person?: Person }) {
  const { t, language } = useWords()
  const { person } = props
  return (
    <div className="mt-3 text-[13px] text-quiet">
      {([['weight', t.people.weightSeries], ['medication', t.people.medicationSeries]] as const).map(([page, text]) => (
        <p key={page} className="py-1">
          {person ? <Link to={`/p/${person.id}/results/${page}`} className="font-medium text-accent">{text}</Link> : text}
        </p>
      ))}
      {person?.weight_kg != null && (
        <span className="mt-1 block">{t.people.weightFallback(showNumber(person.weight_kg, language))}</span>
      )}
    </div>
  )
}

export function PeoplePage() {
  const { t } = useWords()
  const { me, people } = useSignedIn()
  const { personId } = useParams()
  const person = people.find((one) => one.id === personId)
  // Without one in the address, the person whose results were open.
  const last = people.find((one) => one.id === lastPerson.get(me.id)) ?? people[0]
  if (!person && last) return <Navigate replace to={`/settings/people/${last.id}`} />
  return (
    <>
      <SettingsTitle title={t.settings.people} intro={t.people.intro} />
      {people.length === 0 && <p className="mb-3">{t.people.empty}</p>}
      <ul className="flex flex-wrap gap-2">
        {people.map((one) => (
          <li key={one.id}>
            <Link
              to={`/settings/people/${one.id}`}
              aria-current={one.id === personId ? 'true' : undefined}
              className={`block min-h-14 rounded-lg border px-4 py-1.5 ${one.id === personId ? 'border-accent bg-surface' : 'border-line'}`}
            >
              <strong className="font-semibold">{one.name}</strong>
              <span className="block text-[13px] text-quiet">{t.people.role[one.role]}</span>
            </Link>
          </li>
        ))}
        <li>
          <Link to="/welcome" className="flex min-h-14 items-center px-4 font-medium text-accent">
            {t.nav.addPerson}
          </Link>
        </li>
      </ul>
      {person && <OnePerson key={person.id} person={person} />}
    </>
  )
}

function OnePerson(props: { person: Person }) {
  const { t } = useWords()
  const { reload } = useSignedIn()
  const { person } = props
  const mine = person.role === 'owner'
  return (
    <>
      {!mine && (
        <Notice className="mt-5">
          {t.people.theirs(person.owner)}{' '}
          {person.role === 'edit' ? t.people.editToo : t.people.viewOnly}
        </Notice>
      )}
      <Section title={t.people.profile}>
        {person.role === 'view' ? (
          <ReadOnlyProfile person={person} />
        ) : (
          <ProfileForm
            person={person}
            button={t.common.save}
            save={async (changes) => {
              if (Object.keys(changes).length) await patch(`/people/${person.id}`, changes)
              await reload()
            }}
          />
        )}
      </Section>
      {mine && <Sharing person={person} />}
      <Section title={t.people.data}>
        <div className="flex flex-wrap gap-2.5">
          {mine ? (
            <>
              <Transfer person={person} />
              <Delete person={person} />
            </>
          ) : (
            <Leave person={person} />
          )}
        </div>
      </Section>
    </>
  )
}

function ReadOnlyProfile(props: { person: Person }) {
  const { t, date, language } = useWords()
  const { person } = props
  const none = t.people.notGiven
  const lines: [string, string][] = [
    [t.people.birthDate, person.birth_date ? date(`${person.birth_date}T12:00:00`) : none],
    [t.people.sex, person.sex ? t.people.sexes[person.sex] : none],
    [t.people.height, showNumber(person.height_cm, language) || none],
    [t.people.context, person.context || none],
  ]
  return (
    <>
      <dl className="grid gap-x-4 gap-y-3.5 sm:grid-cols-2">
        {lines.map(([label, value]) => (
          <div key={label} className="min-w-0 last:sm:col-span-2">
            <dt className="text-[13px] text-quiet">{label}</dt>
            <dd className="break-words whitespace-pre-line">{value}</dd>
          </div>
        ))}
      </dl>
      <ElsewhereLinks person={person} />
    </>
  )
}

type Right = 'view' | 'edit'

function useRights() {
  const { t } = useWords()
  return [['view', t.people.canView], ['edit', t.people.canEdit]] as [Right, string][]
}

function Sharing(props: { person: Person }) {
  const { t } = useWords()
  const { me, reload } = useSignedIn()
  const { person } = props
  const rights = useRights()
  const [open, setOpen] = useState(false)
  const { busy, error, run } = useAction()
  const change = (action: () => Promise<unknown>) =>
    run(async () => {
      await action()
      await reload()
    })
  return (
    <Section title={t.people.access}>
      <ul>
        <Row title={`${me.name}`} detail={t.people.onlyYou}>
          <span className="text-quiet">{t.people.owner}</span>
        </Row>
        {person.shares?.map((share) => {
          const path = `/people/${person.id}/shares/${share.account_id}`
          return (
            <Row key={share.account_id} title={share.name}>
              <select
                aria-label={t.people.roleFor(share.name)}
                className="field max-w-[180px]"
                value={share.role}
                disabled={busy}
                onChange={(event) => change(() => patch(path, { role: event.target.value }))}
              >
                {rights.map(([value, name]) => (
                  <option key={value} value={value}>
                    {name}
                  </option>
                ))}
              </select>
              <Button
                look="link"
                disabled={busy}
                aria-label={t.people.removeAccess(share.name)}
                onClick={() => change(() => remove(path))}
              >
                {t.common.remove}
              </Button>
            </Row>
          )
        })}
      </ul>
      <Message text={error} />
      <Button look="link" className="mt-1.5" onClick={() => setOpen(true)}>
        {t.people.share}
      </Button>
      {open && <ShareDialog person={person} onClose={() => setOpen(false)} />}
    </Section>
  )
}

function ShareDialog(props: { person: Person; onClose: () => void }) {
  const { t } = useWords()
  const { reload } = useSignedIn()
  const rights = useRights()
  const [name, setName] = useState('')
  const [role, setRole] = useState<Right>('view')
  const { busy, error, run } = useAction()
  async function send() {
    if (!(await run(() => post(`/people/${props.person.id}/shares`, { name, role })))) return
    await reload()
    props.onClose()
  }
  return (
    <FormDialog open onClose={props.onClose} title={t.people.shareTitle(props.person.name)}
      text={t.people.shareText} button={t.people.shareButton} busy={busy} error={error} onSubmit={send}>
      <TextField label={t.people.accountName} required autoComplete="off" value={name}
        onChange={(event) => setName(event.target.value)} />
      <SelectField label={t.people.right} value={role} onPick={setRole} options={rights} />
    </FormDialog>
  )
}

function Transfer(props: { person: Person }) {
  const { t } = useWords()
  const { reload } = useSignedIn()
  const rights = useRights()
  const [open, setOpen] = useState(false)
  const [name, setName] = useState('')
  const [keep, setKeep] = useState<Right | ''>('edit')
  const { busy, error, setError, run } = useAction()
  async function send() {
    const path = `/people/${props.person.id}/transfer`
    if (!(await run(() => post(path, { name, keep: keep || null })))) return
    setOpen(false)
    await reload()
  }
  return (
    <>
      <Button onClick={() => { setName(''); setError(null); setOpen(true) }}>{t.people.transfer}</Button>
      <FormDialog open={open} onClose={() => setOpen(false)}
        title={t.people.transferTitle(props.person.name)} text={t.people.transferText}
        button={t.people.transferButton} busy={busy} error={error} onSubmit={send}>
        <TextField label={t.people.accountName} required autoComplete="off" value={name}
          onChange={(event) => setName(event.target.value)} />
        <SelectField<Right | ''> label={t.people.keep} value={keep} onPick={setKeep}
          options={[...rights, ['', t.people.keepNone]]} />
      </FormDialog>
    </>
  )
}

function Delete(props: { person: Person }) {
  const { t } = useWords()
  const { reload } = useSignedIn()
  const [open, setOpen] = useState(false)
  const [name, setName] = useState('')
  const { busy, error, setError, run } = useAction()
  async function send() {
    if (!(await run(() => post(`/people/${props.person.id}/delete`, { name })))) return
    // The page then shows somebody else.
    await reload()
  }
  return (
    <>
      <Button look="danger" onClick={() => { setName(''); setError(null); setOpen(true) }}>
        {t.people.delete}
      </Button>
      <FormDialog open={open} onClose={() => setOpen(false)} danger
        title={t.people.deleteTitle(props.person.name)} text={t.people.deleteText}
        button={t.people.delete} busy={busy} error={error} onSubmit={send}>
        <TextField label={t.people.deleteConfirm(props.person.name)} required autoComplete="off"
          value={name} onChange={(event) => setName(event.target.value)} />
      </FormDialog>
    </>
  )
}

function Leave(props: { person: Person }) {
  const { t } = useWords()
  const { reload } = useSignedIn()
  const [open, setOpen] = useState(false)
  const { busy, error, run } = useAction()
  async function send() {
    if (!(await run(() => post(`/people/${props.person.id}/leave`)))) return
    // The page then shows somebody else.
    await reload()
  }
  return (
    <>
      <Button onClick={() => setOpen(true)}>{t.people.leave}</Button>
      <FormDialog open={open} onClose={() => setOpen(false)}
        title={t.people.leaveTitle(props.person.name)} text={t.people.leaveText}
        button={t.people.leave} busy={busy} error={error} onSubmit={send} />
    </>
  )
}
