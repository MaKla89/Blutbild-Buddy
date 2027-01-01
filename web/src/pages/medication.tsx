import { type ReactNode, useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { type Medication, type MedicationStep, post, put, remove } from '../api'
import { usePerson } from '../data'
import { useWords } from '../i18n'
import { isStopped, isTaken, useMedicationWords } from '../medication'
import { SCROLL } from '../scroll'
import {
  Button, FormDialog, LinkButton, Message, Notice, onSubmit, Row, Section, SelectField, TextField, useAction, useWide,
} from '../ui'
import { Check } from './model'
import { readNumber } from './people'
import { FORM } from './result-form'
import { today } from './risks'

/** What is taken and was taken, with every dose. The course over time is under the trends. */
export function MedicationPage(props: { id?: string }) {
  const { t } = useWords()
  const { everything, person, canEdit, to } = usePerson()
  const { when, dose } = useMedicationWords()
  const all = everything.medications
  const adding = props.id === 'new' && canEdit
  const chosen = all.find((one) => one.id === props.id)
  const open = Boolean(chosen) || adding
  const selected = chosen ?? (adding ? undefined : all[0])
  // On a phone nothing is open at first, so nothing may look chosen.
  const shows = useWide() || open
  const m = t.medication
  return (
    <div className="mt-5 flex flex-wrap items-start gap-x-12 gap-y-8">
      <div data-list className={`min-w-0 flex-[2_1_min(480px,100%)] ${open ? 'max-lg:hidden' : ''}`}>
        <h2 className="text-[17px] font-semibold">{m.title}</h2>
        <p className="mt-1 max-w-[72ch] text-quiet">{all.length || canEdit ? m.intro : m.emptyView}</p>
        {!all.length && canEdit && person.context && (
          <Notice className="mt-4 max-w-[72ch]">
            <p>{m.inProfile}</p>
            <blockquote className="mt-1.5 break-words whitespace-pre-line text-quiet">{person.context}</blockquote>
          </Notice>
        )}
        {([true, false] as const).map((taken) => {
          const mine = all.filter((one) => isTaken(one) === taken)
          if (!mine.length) return null
          return (
            <section key={String(taken)} className="mt-5">
              <h3 className="border-b border-edge pb-1.5 text-[13px] font-medium text-quiet">{taken ? m.now : m.earlier}</h3>
              <ul>
                {mine.map((one) => (
                  <li key={one.id}>
                    <Link
                      to={to(`results/medication/${one.id}`)}
                      state={SCROLL.beside}
                      aria-current={shows && one === selected ? 'true' : undefined}
                      className={`flex min-h-14 flex-wrap justify-between gap-x-5 border-b border-line px-3 py-2.5 hover:bg-surface ${shows && one === selected ? 'chosen-row' : ''}`}
                    >
                      <span className="min-w-0 flex-[1_1_200px] break-words">
                        <strong className="font-semibold">{one.name}</strong>
                        {one.substance && <span className="block text-[13px] text-quiet">{one.substance}</span>}
                      </span>
                      <span className="text-[13px]">
                        {taken && <span className="block">{dose(one.steps.at(-1)!)}</span>}
                        <span className="block text-quiet">{(taken ? m.since : m.until)(when(one.steps.at(-1)!))}</span>
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            </section>
          )
        })}
        <div className="mt-4 flex flex-wrap items-center gap-x-5 gap-y-2">
          {canEdit && <LinkButton look="normal" to={to('results/medication/new')} state={SCROLL.beside}>{m.add}</LinkButton>}
          {all.length > 0 && <LinkButton to={to('trends/medication')}>{t.trends.open}</LinkButton>}
        </div>
        {all.length > 0 && <p className="mt-3 max-w-[72ch] text-[13px] text-quiet">{m.noCheck}</p>}
      </div>
      {(selected || adding) && (
        <section aria-label={m.selected} data-entry className={`min-w-0 flex-[1_1_340px] ${open ? '' : 'max-lg:hidden'}`}>
          <LinkButton to={to('results/medication')} state={SCROLL.back} className="lg:hidden">{m.back}</LinkButton>
          {selected ? <Detail key={selected.id} medication={selected} /> : <AddMedication />}
        </section>
      )}
    </div>
  )
}

function AddMedication() {
  const { t } = useWords()
  const { base, reload, to } = usePerson()
  const navigate = useNavigate()
  const [name, setName] = useState('')
  const [substance, setSubstance] = useState('')
  return (
    <>
      <h2 className="text-2xl leading-tight font-semibold tracking-tight">{t.medication.add}</h2>
      <StepForm
        kind="start"
        onSave={async (first) => {
          const { id } = await post<{ id: string }>(`${base}/medications`, { name, substance, first })
          await reload()
          navigate(to(`results/medication/${id}`), { replace: true, state: SCROLL.beside })
        }}
      >
        <NameFields name={name} substance={substance} onName={setName} onSubstance={setSubstance} />
      </StepForm>
    </>
  )
}

function NameFields(props: {
  name: string; substance: string; onName: (text: string) => void; onSubstance: (text: string) => void
}) {
  const { t } = useWords()
  return (
    <>
      <TextField className="col-span-full" label={t.medication.name} help={t.medication.nameHelp} required maxLength={100} autoComplete="off" value={props.name} onChange={(event) => props.onName(event.target.value)} />
      <TextField className="col-span-full" label={t.medication.substance} help={t.medication.substanceHelp} maxLength={100} autoComplete="off" value={props.substance} onChange={(event) => props.onSubstance(event.target.value)} />
    </>
  )
}

/** What is open: the form for a change, for one entry of the course, or for the name. */
type Open = 'change' | 'name' | number | null

function Detail(props: { medication: Medication }) {
  const { t } = useWords()
  const { base, canEdit, reload, to } = usePerson()
  const { when, dose } = useMedicationWords()
  const navigate = useNavigate()
  const { medication: one } = props
  const [open, setOpen] = useState<Open>(null)
  const [deleting, setDeleting] = useState<MedicationStep | 'all' | null>(null)
  const { busy, error, setError, run } = useAction()
  const m = t.medication
  const path = `${base}/medications/${one.id}`
  const last = one.steps.at(-1)!
  const taken = isTaken(one)
  const close = () => setOpen(null)
  const saved = async (work: Promise<unknown>) => { await work; await reload(); close() }
  const ask = (what: MedicationStep | 'all') => { setError(null); setDeleting(what) }
  return (
    <>
      <h2 className="text-2xl leading-tight font-semibold tracking-tight break-words">{one.name}</h2>
      {one.substance && <p className="mt-1 break-words text-quiet">{one.substance}</p>}
      <p className="mt-2">{taken ? `${dose(last)}, ${m.since(when(last))}` : m.until(when(last))}</p>
      {canEdit && open !== 'change' && (
        <Button look="primary" className="mt-3" onClick={() => setOpen('change')}>{taken ? m.change : m.again}</Button>
      )}
      {open === 'change' && (
        <StepForm
          kind={taken ? 'change' : 'start'} start={one.steps.findLast((step) => !isStopped(step))} onCancel={close}
          onSave={(step) => saved(post(`${path}/steps`, step))}
        />
      )}
      <Section title={m.course}>
        <ul>
          {[...one.steps].reverse().map((step) => open === step.id ? (
            <li key={step.id} className="border-b border-line pb-4">
              <StepForm
                kind={step === one.steps[0] ? 'start' : 'change'} start={step} edit onCancel={close}
                onSave={(change) => saved(put(`${path}/steps/${step.id}`, { ...change, seen: step }))}
              />
            </li>
          ) : (
            <Row
              key={step.id}
              title={<span className="font-medium">{dose(step)}</span>}
              detail={<>{m.from(when(step))}{step.reason && <span className="block">{m.reason}: {step.reason}</span>}</>}
            >
              {canEdit && (
                <>
                  <Button look="link" aria-label={`${t.common.change}: ${dose(step)}, ${m.from(when(step))}`} onClick={() => setOpen(step.id)}>{t.common.change}</Button>
                  {one.steps.length > 1 && <Button look="remove" aria-label={`${t.common.remove}: ${dose(step)}, ${m.from(when(step))}`} onClick={() => ask(step)}>{t.common.remove}</Button>}
                </>
              )}
            </Row>
          ))}
        </ul>
      </Section>
      {canEdit && (open === 'name' ? (
        <NameForm medication={one} onCancel={close} onSave={(names) => saved(put(path, { ...names, seen: one }))} />
      ) : (
        <div className="mt-4 flex flex-wrap gap-2.5">
          <Button onClick={() => setOpen('name')}>{m.rename}</Button>
          <Button look="danger" onClick={() => ask('all')}>{m.delete}</Button>
        </div>
      ))}
      {deleting && (
        <FormDialog
          open
          danger
          onClose={() => setDeleting(null)}
          title={deleting === 'all' ? m.deleteTitle(one.name) : m.removeTitle}
          text={deleting === 'all' ? m.deleteText : `${dose(deleting)}, ${m.from(when(deleting))}. ${m.removeText}`}
          button={deleting === 'all' ? m.delete : t.common.remove}
          busy={busy}
          error={error}
          onSubmit={() => run(async () => {
            if (deleting === 'all') {
              await remove(path)
              navigate(to('results/medication'), { replace: true })
            } else await remove(`${path}/steps/${deleting.id}`)
            await reload()
            setDeleting(null)
          })}
        />
      )}
    </>
  )
}

function NameForm(props: {
  medication: Medication
  onSave: (names: Pick<Medication, 'name' | 'substance'>) => Promise<unknown>
  onCancel: () => void
}) {
  const [name, setName] = useState(props.medication.name)
  const [substance, setSubstance] = useState(props.medication.substance)
  const { busy, error, run } = useAction()
  return (
    <form className={FORM} onSubmit={onSubmit(() => void run(() => props.onSave({ name, substance })))}>
      <NameFields name={name} substance={substance} onName={setName} onSubstance={setSubstance} />
      <Buttons busy={busy} error={error} onCancel={props.onCancel} />
    </form>
  )
}

function Buttons(props: { busy: boolean; error: string | null; onCancel?: () => void }) {
  const { t } = useWords()
  return (
    <div className="col-span-full grid gap-3">
      <Message text={props.error} />
      <div className="flex flex-wrap gap-2.5">
        <Button type="submit" look="primary" disabled={props.busy}>{t.common.save}</Button>
        {props.onCancel && <Button onClick={props.onCancel}>{t.common.cancel}</Button>}
      </div>
    </div>
  )
}

type Text = Omit<MedicationStep, 'id'>

/** One entry of the course. `start`: what the form begins with. A new entry has its own day and reason. */
function StepForm(props: {
  kind: 'start' | 'change'
  start?: MedicationStep
  edit?: boolean
  onSave: (step: Text) => Promise<unknown>
  onCancel?: () => void
  children?: ReactNode
}) {
  const { t, number, language } = useWords()
  const { start, edit } = props
  const m = t.medication
  const [precision, setPrecision] = useState(edit ? start!.precision : 'day')
  const [day, setDay] = useState(edit ? start!.day : today())
  const [year, setYear] = useState(day.slice(0, 4))
  const [month, setMonth] = useState(day.slice(5, 7))
  const [ended, setEnded] = useState(Boolean(edit && isStopped(start!)))
  const [amount, setAmount] = useState(start?.amount ? number(start.amount) : '')
  const [unit, setUnit] = useState(start?.unit ?? 'mg')
  const [frequency, setFrequency] = useState(start?.frequency ?? (start ? '' : 'daily'))
  const [reason, setReason] = useState(edit ? start!.reason : '')
  const { busy, error, run } = useAction()
  const value = readNumber(amount)
  const wrong = value === undefined || (value !== null && value < 0)
  const stops = ended || value === 0
  const months = new Intl.DateTimeFormat(language, { month: 'long' })
  const pick = (next: typeof precision) => {
    // What is known already goes along, in both directions.
    if (precision === 'day' && day) { setYear(day.slice(0, 4)); setMonth(day.slice(5, 7)) }
    if (precision !== 'day' && next === 'day') setDay('')
    setPrecision(next)
  }
  const send = () => {
    if (!ended && wrong) return
    void run(() => props.onSave({
      day: precision === 'day' ? day : `${year.padStart(4, '0')}-${precision === 'month' ? month : '01'}-01`,
      precision, reason,
      amount: stops ? 0 : value!,
      unit: stops || value === null ? null : unit,
      frequency: stops ? null : ((frequency || null) as MedicationStep['frequency']),
    }))
  }
  const keep = Object.keys(m.frequencies) as (keyof typeof m.frequencies)[]
  return (
    <form className={FORM} onSubmit={onSubmit(send)}>
      {props.children}
      {props.kind === 'change' && (
        <div className="col-span-full"><Check label={m.ended} checked={ended} onChange={setEnded} /></div>
      )}
      <SelectField
        className={precision === 'month' ? 'col-span-full' : ''}
        label={m.precision}
        value={precision}
        onPick={pick}
        options={(['day', 'month', 'year'] as const).map((one) => [one, m.precisions[one]] as const)}
      />
      {precision === 'day' ? (
        <TextField label={stops ? m.endDay : m.startDay} type="date" required max={today()} value={day} onChange={(event) => setDay(event.target.value)} />
      ) : (
        <>
          {precision === 'month' && (
            <SelectField
              label={m.month}
              value={month}
              onPick={setMonth}
              options={Array.from({ length: 12 }, (_, index) => [String(index + 1).padStart(2, '0'), months.format(new Date(2000, index, 1))] as const)}
            />
          )}
          <TextField label={m.year} type="number" required min={1900} max={Number(today().slice(0, 4))} value={year} onChange={(event) => setYear(event.target.value)} />
        </>
      )}
      {!ended && (
        <>
          <TextField label={m.amount} help={m.amountHelp} error={wrong ? t.people.numberWrong : undefined} inputMode="decimal" autoComplete="off" value={amount} onChange={(event) => setAmount(event.target.value)} />
          <SelectField
            label={t.values.unit}
            value={unit}
            onPick={setUnit}
            options={Object.entries(m.units).map(([id, [, many]]) => [id, many] as const)}
          />
          <SelectField
            className="col-span-full"
            label={m.frequency}
            help={m.frequencyHelp}
            value={frequency}
            onPick={setFrequency}
            options={[...keep.map((one) => [one, m.frequencies[one]] as const), ['', m.frequencyUnknown] as const]}
          />
        </>
      )}
      <TextField
        className="col-span-full" maxLength={300} value={reason} onChange={(event) => setReason(event.target.value)}
        label={stops ? m.reasons.stop : m.reasons[props.kind]} help={stops ? m.reasonHelp.stop : m.reasonHelp[props.kind]}
      />
      <Buttons busy={busy} error={error} onCancel={props.onCancel} />
    </form>
  )
}
