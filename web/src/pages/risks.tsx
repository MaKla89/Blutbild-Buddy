import { useState } from 'react'
import { Link, useParams } from 'react-router'
import { put, remove, type Risk, type Urgency } from '../api'
import type { AreaId } from '../BodyMap'
import { usePerson } from '../data'
import { useWords } from '../i18n'
import { ModelText, WriteTexts } from '../texts'
import { Button, FormDialog, LinkButton, Message, Notice, PageTitle, TextField, useAction } from '../ui'
import { Dot, StateIcon, URGENCY_STATE, useValues } from '../values'
import { FindingCard } from './finding-card'

const URGENCIES: Urgency[] = ['act', 'discuss', 'watch']

export function useRiskWords() {
  const { t, list, date } = useWords()
  const { knowledge, everything } = usePerson()
  const areaName = (id: string) => t.areas[id as AreaId] ?? knowledge.area(id)
  function title(one: Risk): string {
    const marker = knowledge.marker(one.markers[0] ?? null)
    if (one.kind === 'pattern') return knowledge.pattern(one.pattern)
    if (one.kind === 'finding')
      return everything.findings.find((finding) => finding.id === one.finding)?.title ?? ''
    if (one.kind === 'missing') return t.risks.missingTitle(areaName(one.area))
    if (one.kind === 'readings') return t.pressure.titles[one.reason as 'recent']
    const both = one.markers.length > 1 ? t.pressure.name : marker
    if (one.kind === 'outside') {
      const last = everything.results.find((result) => result.id === one.results.at(-1))
      return t.risks.outside[last?.status === 'above' || last?.status === 'below' ? last.status : 'unexpected'](both)
    }
    return t.risks.moves[one.reason as 'above' | 'below' | 'rise' | 'fall'](both)
  }
  function rule(one: Risk): string {
    const { rules } = knowledge.catalog
    const due = everything.findings.find((finding) => finding.id === one.finding)?.due
    if (one.detail && one.kind === 'readings') {
      const { count, day, systolic, diastolic } = one.detail
      return t.pressure.rules[one.reason as 'recent'](count, `${systolic}/${diastolic} mmHg`, date(day))
    }
    // The values are averages of 30 days then.
    if (everything.results.find((result) => result.id === one.results.at(-1))?.average) {
      if (one.reason === 'again') return t.pressure.rules.again(rules.repeat_reports ?? 2)
      if (one.reason === 'once') return t.pressure.rules.once
    }
    switch (one.reason) {
      case 'again': return t.risks.rules.again(rules.repeat_reports ?? 2)
      case 'above':
      case 'below': return t.risks.rules.trend(rules.trend_reports ?? 3)
      case 'missing': return t.risks.rules.missing(list(one.markers.map((id) => knowledge.marker(id))))
      case 'overdue':
      case 'due': return t.risks.rules[one.reason](due ? date(due) : '')
      case 'very_high':
      case 'very_high_once':
      case 'recent': return ''
      default: return t.risks.rules[one.reason]
    }
  }
  return { title, rule, areaName }
}

export function Risks() {
  const { t, date } = useWords()
  const { everything, reports, to } = usePerson()
  const { title, areaName } = useRiskWords()
  const { '*': rest = '' } = useParams()
  const risks = everything.risks
  const open = risks.find((one) => one.key === rest)
  const selected = open ?? risks[0]
  const act = risks.filter((one) => one.urgency === 'act').length
  const review = reports.filter((one) => one.state === 'review').length
  const list = open ? 'max-lg:hidden' : ''
  // Nothing was looked at, so "no risks" would be a false comfort.
  const empty = !everything.results.length && !everything.findings.length && !everything.readings
  return (
    <>
      {/* On narrow screens the opened entry takes the place of the title. */}
      {open && <h1 className="sr-only lg:hidden">{t.nav.risks}</h1>}
      <div className={list}>
        <PageTitle>{risks.length ? t.overview.risks(risks.length, act) : empty ? t.risks.empty : t.risks.none}</PageTitle>
        <p className="mt-2 max-w-[72ch] text-quiet">{risks.length ? t.risks.intro : empty ? t.risks.emptyText : t.risks.noneText}</p>
        {!empty && <LinkButton to={to('doctor')}>{t.doctor.make}</LinkButton>}
        <WriteTexts kinds={['risk']} label={t.texts.writeRisks} />
        {review > 0 && (
          <Notice className="mt-4 flex flex-wrap items-center justify-between gap-x-6">
            <p>{t.risks.review}</p>
            <LinkButton to={to('reports')}>{t.overview.review(review)}</LinkButton>
          </Notice>
        )}
      </div>
      {selected && (
        <div className="mt-6 flex flex-wrap items-start gap-x-12 gap-y-8 max-lg:mt-4">
          <div className={`min-w-0 flex-[1_1_360px] ${list}`}>
            {URGENCIES.map((urgency) => {
              const mine = risks.filter((one) => one.urgency === urgency)
              if (!mine.length) return null
              return (
                <section key={urgency} className="mb-6">
                  <h2 className="font-semibold">{t.risks.urgency[urgency]}</h2>
                  <p className="border-b border-edge pb-2 text-[13px] text-quiet">
                    {t.risks.urgencyMeans[urgency]}
                  </p>
                  <ul>
                    {mine.map((one) => (
                      <li key={one.key}>
                        <Link
                          to={to(`risks/${encodeURIComponent(one.key)}`)}
                          aria-current={one === selected ? 'true' : undefined}
                          className={`flex min-h-14 items-start gap-3 border-b border-line px-3 py-2.5 hover:bg-surface ${one === selected ? 'bg-surface' : ''}`}
                        >
                          <span className="pt-0.5">
                            <StateIcon state={URGENCY_STATE[urgency]} />
                          </span>
                          <span className="min-w-0 break-words">
                            <strong className="font-semibold">{title(one)}</strong>
                            <span className="block text-[13px] text-quiet">
                              {areaName(one.area)}
                              {one.newest && `, ${date(one.newest)}`}
                              {one.discussed && ` · ${t.risks.discussedShort}`}
                            </span>
                          </span>
                        </Link>
                      </li>
                    ))}
                  </ul>
                </section>
              )
            })}
            <p className="text-[13px] text-quiet">{t.risks.fixedRules}</p>
          </div>
          <section aria-label={t.risks.selected} className={`min-w-0 flex-[1_1_min(420px,100%)] ${open ? '' : 'max-lg:hidden'}`}>
            <LinkButton to={to('risks')} className="lg:hidden">{t.risks.back}</LinkButton>
            <Detail key={selected.key} risk={selected} />
          </section>
        </div>
      )}
    </>
  )
}

function Detail(props: { risk: Risk }) {
  const { t, date, list } = useWords()
  const { everything, knowledge, text, canEdit, base, reload, to } = usePerson()
  const { title, rule, areaName } = useRiskWords()
  const values = useValues()
  const { risk } = props
  const finding = everything.findings.find((one) => one.id === risk.finding)
  const { busy, error, run } = useAction()
  const [marking, setMarking] = useState(false)
  const path = `${base}/risks/${encodeURIComponent(risk.key)}/discussed`
  return (
    <>
      <h2 className="text-2xl leading-tight font-semibold tracking-tight">{title(risk)}</h2>
      <p className="mt-1 flex items-center gap-1.5 text-quiet">
        <StateIcon state={URGENCY_STATE[risk.urgency]} size={18} />
        {t.risks.urgency[risk.urgency]}, {areaName(risk.area)}
      </p>
      {risk.urgency === 'act' && risk.kind !== 'finding' && (
        <Notice className="mt-4 border border-bad">
          <p className="font-semibold">{t.risks.today}</p>
          <p className="mt-1">{t.risks.emergency}</p>
        </Notice>
      )}
      <h3 className="mt-4 font-semibold">{t.risks.why}</h3>
      <p className="max-w-[64ch]">{rule(risk)}</p>
      {!risk.urgency_known && <p className="mt-2 max-w-[64ch] text-quiet">{t.risks.unknownUrgency(list(risk.without_limit.map((id) => knowledge.marker(id))))}</p>}

      <div className="mt-5 rounded-lg bg-surface px-4.5 py-4">
        <ModelText kind="risk" textKey={risk.key} name={title(risk)} saved={text('risk', risk.key)} />
      </div>

      <h3 className="mt-5 border-b border-line pb-1 font-semibold">{t.risks.basedOn}</h3>
      {finding && <FindingCard finding={finding} />}
      <ul>
        {[...risk.results].reverse().map((id) => {
          const one = everything.results.find((result) => result.id === id)
          if (!one) return null
          return (
            <li key={id} className="flex min-h-14 flex-wrap items-center justify-between gap-x-5 border-b border-line py-1.5">
              <span className="min-w-0 flex-[1_1_180px]">
                {values.name(one)} <strong className="font-semibold">{values.withUnit(one)}</strong>
                <span className="flex items-center gap-1.5 text-[13px] text-quiet">
                  <Dot one={one} />
                  {values.status(one)}, {values.range(one.range)}, {values.when(one)}
                </span>
              </span>
              {one.marker_id && (
                <LinkButton
                  to={to(`results/trends/${encodeURIComponent(one.marker_id)}`)}
                  aria-label={`${t.overview.openTrend}: ${values.name(one)}`}
                >
                  {t.risks.trend}
                </LinkButton>
              )}
            </li>
          )
        })}
      </ul>
      {risk.kind === 'readings' && (
        <LinkButton to={to('results/pressure')}>{t.pressure.open}</LinkButton>
      )}
      {risk.kind === 'finding' && (
        <LinkButton to={to(`results/findings/${risk.finding}`)}>{t.risks.toFinding}</LinkButton>
      )}

      {(risk.discussed || canEdit) && (
        <section className="mt-5">
          <h3 className="font-semibold">{t.risks.discussion}</h3>
          {risk.discussed ? (
            <>
              <p className="mt-1">{t.risks.discussedOn(date(risk.discussed.date), risk.discussed.by)}</p>
              {risk.discussed.note && <p className="mt-1 max-w-[64ch] whitespace-pre-line">{risk.discussed.note}</p>}
              <p className="mt-1 text-[13px] text-quiet">{t.risks.stays}</p>
            </>
          ) : (
            <p className="mt-1 text-[13px] text-quiet">{t.risks.notDiscussed}</p>
          )}
          {canEdit && (
            <div className="mt-2 flex flex-wrap items-center gap-x-5">
              <Button onClick={() => setMarking(true)}>
                {risk.discussed ? t.common.change : t.risks.mark}
              </Button>
              {risk.discussed && (
                <Button look="link" disabled={busy} onClick={() => run(async () => { await remove(path); await reload() })}>
                  {t.common.remove}
                </Button>
              )}
            </div>
          )}
        </section>
      )}
      <Message text={marking ? null : error} />
      {marking && (
        <MarkDialog
          risk={risk}
          onClose={() => setMarking(false)}
          onSave={async (body) => {
            await put(path, body)
            await reload()
          }}
        />
      )}
    </>
  )
}

export const today = () => new Date().toLocaleDateString('sv')

function MarkDialog(props: {
  risk: Risk
  onClose: () => void
  onSave: (body: { date: string; note: string }) => Promise<void>
}) {
  const { t } = useWords()
  const { busy, error, run } = useAction()
  const [day, setDay] = useState(props.risk.discussed?.date ?? today())
  const [note, setNote] = useState(props.risk.discussed?.note ?? '')
  return (
    <FormDialog
      open
      onClose={props.onClose}
      title={t.risks.mark}
      text={t.risks.stays}
      button={t.common.save}
      busy={busy}
      error={error}
      onSubmit={async () => {
        if (await run(() => props.onSave({ date: day, note }))) props.onClose()
      }}
    >
      <TextField label={t.values.date} type="date" required max={today()} value={day} onChange={(event) => setDay(event.target.value)} />
      <TextField label={t.values.note} help={t.risks.noteHelp} maxLength={500} value={note} onChange={(event) => setNote(event.target.value)} />
    </FormDialog>
  )
}
