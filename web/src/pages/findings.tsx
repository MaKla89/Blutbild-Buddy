import { useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { type Finding, type FollowUp, post, put, remove } from '../api'
import type { AreaId } from '../BodyMap'
import { usePerson } from '../data'
import { useWords } from '../i18n'
import { SCROLL } from '../scroll'
import {
  Button, Field, FormDialog, LinkButton, Message, onSubmit, SelectField, TextField, useAction, useWide,
} from '../ui'
import { AiMark } from '../values'
import { AiNotice } from './ai-notice'
import { useFollowUp } from './finding-card'
import { FORM } from './result-form'
import { today } from './risks'

const GROUPS: FollowUp[] = ['needed', 'planned', 'none']
export type FindingText = Pick<Finding, 'title' | 'quote' | 'area' | 'follow_up' | 'due' | 'note'>

export function Findings(props: { id?: string }) {
  const { t, date } = useWords()
  const { everything, knowledge, canEdit, to } = usePerson()
  const followUp = useFollowUp()
  const findings = everything.findings
  const adding = props.id === 'new' && canEdit
  const chosen = findings.find((one) => one.id === props.id)
  const open = Boolean(chosen) || adding
  const selected = chosen ?? (adding ? undefined : findings[0])
  // On a phone nothing is open at first, so nothing may look chosen.
  const shows = useWide() || open
  const { due, rest } = useMemo(() => ({
    due: findings.filter((one) => one.follow_up === 'needed').length, rest: findings.length,
  }), [findings])
  return (
    <div className="mt-5 flex flex-wrap items-start gap-x-12 gap-y-8">
      <div data-list className={`min-w-0 flex-[2_1_min(480px,100%)] ${open ? 'max-lg:hidden' : ''}`}>
        <p className="max-w-[72ch]">
          <strong className="font-semibold">{t.findings.count(rest, due)}</strong> {t.findings.intro}
        </p>
        {GROUPS.map((group) => {
          const mine = findings.filter((one) => one.follow_up === group)
          if (!mine.length) return null
          return (
            <section key={group} className="mt-5">
              <h2 className="border-b border-edge pb-1.5 text-[13px] font-medium text-quiet">{t.findings.states[group]}</h2>
              <ul>
                {mine.map((one) => (
                  <li key={one.id}>
                    <Link
                      to={to(`results/findings/${one.id}`)}
                      state={SCROLL.beside}
                      aria-current={shows && one === selected ? 'true' : undefined}
                      className={`flex min-h-14 flex-wrap justify-between gap-x-5 border-b border-line px-3 py-2.5 hover:bg-surface ${shows && one === selected ? 'bg-surface' : ''}`}
                    >
                      <span className="min-w-0 flex-[1_1_240px] break-words">
                        <strong className="font-semibold">{one.title}</strong> {one.ai && <AiMark />}
                        <span className="block text-[13px] text-quiet">{date(one.date)}</span>
                      </span>
                      <span className="text-[13px]">
                        {t.areas[one.area as AreaId] ?? knowledge.area(one.area)}
                        <span className="block text-quiet">{followUp(one)}</span>
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            </section>
          )
        })}
        {canEdit && <LinkButton look="normal" className="mt-4" to={to('results/findings/new')} state={SCROLL.beside}>{t.findings.add}</LinkButton>}
      </div>
      {(selected || adding) && (
        <section aria-label={t.findings.selected} data-entry className={`min-w-0 flex-[1_1_340px] ${open ? '' : 'max-lg:hidden'}`}>
          <LinkButton to={to('results/findings')} state={SCROLL.back} className="lg:hidden">{t.findings.back}</LinkButton>
          <FindingForm key={selected?.id ?? 'new'} finding={selected} />
        </section>
      )}
    </div>
  )
}

function FindingForm(props: { finding?: Finding }) {
  const { t, date } = useWords()
  const { base, canEdit, reload, to } = usePerson()
  const navigate = useNavigate()
  const { finding } = props
  const [text, setText] = useState<FindingText>(
    finding ?? { title: '', quote: '', area: 'other', follow_up: 'none', due: null, note: '' },
  )
  const [day, setDay] = useState(finding?.date ?? today())
  // What this form began with. The list around it may be loaded again while somebody types.
  const [seen, setSeen] = useState(finding)
  const [saved, setSaved] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const { busy, error, setError, run } = useAction()
  const followUp = useFollowUp()
  const send = () =>
    run(async () => {
      const { title, quote, area, follow_up, due, note } = text
      const body = { title, quote, area, follow_up, due, note, date: day }
      if (finding) {
        setSeen(await put<Finding>(`${base}/findings/${finding.id}`, { ...body, seen }))
        await reload()
        setSaved(true)
      } else {
        const { id } = await post<{ id: string }>(`${base}/findings`, body)
        await reload()
        navigate(to(`results/findings/${id}`), { replace: true, state: SCROLL.beside })
      }
    })
  return (
    <>
      <h2 className="text-2xl leading-tight font-semibold tracking-tight break-words">{finding?.title ?? t.findings.add}</h2>
      {finding && <p className="mt-1 text-quiet">{date(finding.date)}. {followUp(finding)}</p>}
      {finding?.ai && <AiNotice path={`${base}/findings/${finding.id}`} onDone={reload} />}
      {finding?.quote && (
        <>
          <h3 className="mt-4 mb-1.5 text-[13px] font-medium text-quiet">{t.findings.wording}</h3>
          <blockquote className="paper whitespace-pre-line">{finding.quote}</blockquote>
        </>
      )}
      {finding?.report_id && (
        <LinkButton to={to(`reports/${finding.report_id}${finding.page ? `?page=${finding.page}` : ''}`)}>{t.results.openReport}</LinkButton>
      )}
      {canEdit ? (
        <form className={FORM} onSubmit={onSubmit(send)}>
          <FindingFields text={text} onChange={(one) => { setText(one); setSaved(false) }} withQuote={!finding} />
          <TextField className="col-span-full" label={t.findings.day} type="date" required max={today()} value={day} onChange={(event) => setDay(event.target.value)} />
          <div className="col-span-full grid gap-3">
            <Message text={deleting ? null : error} />
            <Message good text={saved ? t.common.saved : null} />
            <div className="flex flex-wrap gap-2.5">
              <Button type="submit" look="primary" disabled={busy}>{t.common.save}</Button>
              {finding && <Button look="danger" onClick={() => { setError(null); setDeleting(true) }}>{t.findings.delete}</Button>}
            </div>
          </div>
        </form>
      ) : (
        finding?.note && <p className="mt-3 whitespace-pre-line">{finding.note}</p>
      )}
      {deleting && finding && (
        <FormDialog
          open
          danger
          onClose={() => setDeleting(false)}
          title={t.findings.deleteTitle}
          text={t.findings.deleteText}
          button={t.findings.delete}
          busy={busy}
          error={error}
          onSubmit={() => run(async () => { await remove(`${base}/findings/${finding.id}`); navigate(to('results/findings'), { replace: true }); await reload() })}
        />
      )}
    </>
  )
}

export function FindingFields(props: {
  text: FindingText
  onChange: (text: FindingText) => void
  withQuote?: boolean
}) {
  const { t } = useWords()
  const { knowledge } = usePerson()
  const { text } = props
  const set = (part: Partial<FindingText>) => props.onChange({ ...text, ...part })
  return (
    <>
      <TextField className="col-span-full" label={t.findings.short} required maxLength={200} value={text.title} onChange={(event) => set({ title: event.target.value })} />
      {props.withQuote && (
        <Field className="col-span-full" label={t.findings.wording} help={t.findings.wordingHelp}>
          {(link) => <textarea {...link} rows={4} maxLength={2000} className="field py-2" value={text.quote} onChange={(event) => set({ quote: event.target.value })} />}
        </Field>
      )}
      <SelectField
        className="col-span-full"
        label={t.values.area}
        value={text.area}
        onPick={(area) => set({ area })}
        options={knowledge.catalog.areas.map((one) => [one.id, t.areas[one.id as AreaId] ?? knowledge.area(one.id)] as const)}
      />
      <SelectField
        label={t.findings.followUp}
        value={text.follow_up}
        onPick={(follow_up) => set({ follow_up, due: follow_up === 'none' ? null : text.due })}
        options={GROUPS.map((one) => [one, t.findings.states[one]] as const)}
      />
      {text.follow_up !== 'none' && (
        <TextField label={t.findings.due} type="date" value={text.due ?? ''} onChange={(event) => set({ due: event.target.value || null })} />
      )}
      <TextField className="col-span-full" label={t.values.note} help={t.findings.noteHelp} maxLength={500} value={text.note} onChange={(event) => set({ note: event.target.value })} />
    </>
  )
}
