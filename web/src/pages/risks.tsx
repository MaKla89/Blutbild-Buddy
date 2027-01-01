import { useState } from 'react'
import { Link, useParams } from 'react-router'
import { type GlucoseReason, isIncomplete, put, remove, type Result, type Risk, type Urgency, type WeightReason } from '../api'
import type { AreaId } from '../BodyMap'
import { usePerson } from '../data'
import { useWords } from '../i18n'
import { SCROLL } from '../scroll'
import { ModelText, TalkButton } from '../texts'
import { Button, FormDialog, LinkButton, Message, Notice, PageTitle, SubTabs, TextField, useAction, useWide } from '../ui'
import { Dot, homePage, isHomeGlucose, StateIcon, trendPage, URGENCY_STATE, useValues } from '../values'
import { FindingCard } from './finding-card'
import { Holistic } from './holistic'
import { Check } from './model'
import { WriteTexts } from './write-texts'

const URGENCIES: Urgency[] = ['act', 'discuss', 'watch']

export const isGlucoseRisk = (one: Risk) => one.key.startsWith('glucose:')
export const isWeightRisk = (one: Risk) => one.key.startsWith('weight:')
const isBmiRisk = (one: Risk) => one.key === 'weight:obesity'
/** What stands below "discussed": whether the entry can also be clarified. */
const canBeClarified = (one: Risk) => one.to_clarify.length > 0 || isBmiRisk(one)

export function useRiskWords() {
  const { t, list, date, number } = useWords()
  const { knowledge, everything } = usePerson()
  const areaName = (id: string) => t.areas[id as AreaId] ?? knowledge.area(id)
  function title(one: Risk): string {
    const marker = knowledge.marker(one.markers[0] ?? null)
    if (one.kind === 'pattern') return knowledge.pattern(one.pattern)
    if (one.kind === 'finding')
      return everything.findings.find((finding) => finding.id === one.finding)?.title ?? ''
    if (one.kind === 'missing') return t.risks.missingTitle(areaName(one.area))
    if (isWeightRisk(one)) return t.weight.titles[one.reason as WeightReason]
    if (isGlucoseRisk(one)) return t.glucose.titles[one.reason as GlucoseReason]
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
      const { count, day } = one.detail
      if (isWeightRisk(one) && 'value' in one.detail) {
        if (one.reason === 'obesity')
          return t.weight.rules.obesity(count, `${number(one.detail.value)} ${one.detail.unit}`, date(day), everything.settled.includes(one))
        if ('percent' in one.detail)
          return t.weight.rules[one.reason as 'loss'](
            number(one.detail.percent),
            `${number(one.detail.before_value)} ${one.detail.before_unit}`,
            date(one.detail.before_day),
            `${number(one.detail.value)} ${one.detail.unit}`,
            date(day),
          )
      }
      if ('value' in one.detail)
        return t.glucose.rules[one.reason as GlucoseReason](count, `${number(one.detail.value)} ${one.detail.unit}`, date(day))
      const { systolic, diastolic } = one.detail
      return t.pressure.rules[one.reason as 'recent'](count, `${systolic}/${diastolic} mmHg`, date(day))
    }
    // The values are averages then, of 30 days or of six months.
    if (everything.results.find((result) => result.id === one.results.at(-1))?.average) {
      if (one.reason === 'once' && isHomeGlucose(one.markers[0] ?? null)) return t.glucose.rules.once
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
      case 'obesity':
      case 'loss':
      case 'fast_loss':
      case 'very_high':
      case 'very_high_once':
      case 'recent':
      case 'glucose_low':
      case 'glucose_low_once':
      case 'glucose_high':
      case 'glucose_high_once': return ''
      default: return t.risks.rules[one.reason]
    }
  }
  return { title, rule, areaName }
}

/** The points of the fixed rules, and beside them the ideas of the language model. */
export function Risks() {
  const { t } = useWords()
  const { '*': rest = '' } = useParams()
  if (rest !== 'holistic') return <Points />
  return (
    <>
      <PageTitle>{t.holistic.title}</PageTitle>
      <Views />
      <Holistic />
    </>
  )
}

function Views() {
  const { t } = useWords()
  const { to } = usePerson()
  const { '*': rest = '' } = useParams()
  return (
    <SubTabs
      label={t.risks.views}
      tabs={[
        { to: to('risks'), name: t.risks.points, open: rest !== 'holistic' },
        { to: to('risks/holistic'), name: t.holistic.title, open: rest === 'holistic' },
      ]}
    />
  )
}

function Points() {
  const { t, date } = useWords()
  const { everything, reports, to } = usePerson()
  const { title, areaName } = useRiskWords()
  const { '*': rest = '' } = useParams()
  const { risks, settled } = everything
  const open = [...risks, ...settled].find((one) => one.key === rest)
  const selected = open ?? risks[0] ?? settled[0]
  // On a phone nothing is open at first, so nothing may look chosen.
  const shows = useWide() || open !== undefined
  const act = risks.filter((one) => one.urgency === 'act').length
  const review = reports.filter(isIncomplete).length
  const list = open ? 'max-lg:hidden' : ''
  // Nothing was looked at, so "no risks" would be a false comfort.
  const empty = !everything.results.length && !everything.findings.length && !everything.readings && !everything.glucose_readings && !everything.weight_readings
  return (
    <>
      {/* On narrow screens the opened entry takes the place of the title. */}
      {open && <h1 className="sr-only lg:hidden">{t.nav.risks}</h1>}
      <div className={list}>
        <PageTitle>{risks.length ? t.overview.risks(risks.length, act) : empty ? t.risks.empty : t.risks.none}</PageTitle>
        <Views />
        <p className="mt-4 max-w-[72ch] text-quiet">{risks.length ? t.risks.intro : empty ? t.risks.emptyText : settled.length ? t.risks.allClarified : t.risks.noneText}</p>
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
          <div data-list className={`min-w-0 flex-[1_1_360px] lg:-ml-2 lg:max-w-[568px] lg:pl-2 lg:sticky lg:top-4 lg:max-h-[calc(100dvh-2rem)] lg:overflow-y-auto ${list}`}>
            {([...URGENCIES, 'clarified'] as const).map((group) => {
              const mine = group === 'clarified' ? settled : risks.filter((one) => one.urgency === group)
              if (!mine.length) return null
              return (
                <section key={group} className="mb-6">
                  <h2 className="font-semibold">{group === 'clarified' ? t.areaStates.clarified : t.risks.urgency[group]}</h2>
                  <p className="border-b border-edge pb-2 text-[13px] text-quiet">
                    {group === 'clarified' ? t.risks.clarifiedMeans : t.risks.urgencyMeans[group]}
                  </p>
                  <ul>
                    {mine.map((one) => (
                      <li key={one.key}>
                        <Link
                          to={to(`risks/${encodeURIComponent(one.key)}`)}
                          state={SCROLL.beside}
                          aria-current={shows && one === selected ? 'true' : undefined}
                          className={`flex min-h-14 items-start gap-3 border-b border-line px-3 py-2.5 hover:bg-surface ${shows && one === selected ? 'chosen-row' : ''}`}
                        >
                          <span className="pt-0.5">
                            <StateIcon state={group === 'clarified' ? 'clarified' : URGENCY_STATE[group]} />
                          </span>
                          <span className="min-w-0 break-words">
                            <strong className="font-semibold">{title(one)}</strong>
                            <span className="block text-[13px] text-quiet">
                              {areaName(one.area)}
                              {one.newest && `, ${date(one.newest)}`}
                              {group !== 'clarified' && one.discussed && ` · ${t.risks.discussedShort}`}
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
          <section aria-label={t.risks.selected} data-entry className={`min-w-0 flex-[1_1_min(420px,100%)] ${open ? '' : 'max-lg:hidden'}`}>
            <LinkButton to={to('risks')} state={SCROLL.back} className="lg:hidden">{t.risks.back}</LinkButton>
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
  const settled = everything.settled.includes(risk)
  const { said, left, earlier } = useClarified(risk)
  const finding = everything.findings.find((one) => one.id === risk.finding)
  const { busy, error, run } = useAction()
  const [marking, setMarking] = useState(false)
  const [clarifying, setClarifying] = useState<Result[] | null>(null)
  const path = `${base}/risks/${encodeURIComponent(risk.key)}/discussed`
  return (
    <div className="@container">
      <h2 className="text-2xl leading-tight font-semibold tracking-tight">{title(risk)}</h2>
      <p className="mt-1 flex items-center gap-1.5 text-quiet">
        <StateIcon state={settled ? 'clarified' : URGENCY_STATE[risk.urgency]} size={18} />
        {settled ? t.areaStates.clarified : t.risks.urgency[risk.urgency]}, {areaName(risk.area)}
      </p>
      {!settled && risk.urgency === 'act' && risk.kind !== 'finding' && (
        <Notice className="mt-4 border border-bad">
          <p className="font-semibold">{t.risks.today}</p>
          <p className="mt-1">{t.risks.emergency}</p>
        </Notice>
      )}
      <div className="grid items-start gap-x-10 *:min-w-0 @min-[60rem]:grid-cols-2">
      <div>
      <h3 className="mt-4 font-semibold">{t.risks.why}</h3>
      <p className="max-w-[64ch]">{rule(risk)}</p>
      {!settled && !risk.urgency_known && <p className="mt-2 max-w-[64ch] text-quiet">{t.risks.unknownUrgency(list(risk.without_limit.map((id) => knowledge.marker(id))))}</p>}

      <div className="mt-5 rounded-lg bg-surface px-4.5 py-4">
        <ModelText kind="risk" textKey={risk.key} name={title(risk)} saved={text('risk', risk.key)} />
      </div>
      <TalkButton about="risk" textKey={risk.key} className="mt-3" />
      </div>

      <div>
      <h3 className="mt-5 border-b border-line pb-1 font-semibold @min-[60rem]:mt-4">{t.risks.basedOn}</h3>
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
                {one.note && <span className="block max-w-[64ch] text-[13px] break-words text-quiet">{t.values.note}: {one.note}</span>}
              </span>
              {one.marker_id && (
                <LinkButton
                  to={to(trendPage(one))}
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
        isWeightRisk(risk)
          ? <LinkButton to={to('trends/weight')}>{t.weight.open}</LinkButton>
          : isGlucoseRisk(risk)
            ? <LinkButton to={to(homePage(risk.markers[0] ?? '') ?? 'trends/glucose')}>{t.glucose.open}</LinkButton>
            : <LinkButton to={to('trends/pressure')}>{t.pressure.open}</LinkButton>
      )}
      {risk.kind === 'finding' && (
        <LinkButton to={to(`results/findings/${risk.finding}`)}>{t.risks.toFinding}</LinkButton>
      )}

      {(said.length > 0 || earlier || (canEdit && left.length > 0)) && (
        <section className="mt-5">
          <h3 className="font-semibold">{t.risks.clarified}</h3>
          {said.map((one) => (
            <div key={one.id} className="mt-1">
              <p>{risk.to_clarify.length > 1 && `${values.name(one)}: `}{t.risks.clarifiedOn(date(one.clarified!.date), one.clarified!.by)}</p>
              <p className="max-w-[64ch] whitespace-pre-line break-words">{one.clarified!.note}</p>
              {canEdit && (
                <div className="mt-2 flex flex-wrap items-center gap-x-5">
                  <Button aria-label={`${t.common.change}: ${values.name(one)}`} onClick={() => setClarifying([one])}>{t.common.change}</Button>
                  <Button look="link" disabled={busy} aria-label={`${t.risks.notClarified}: ${values.name(one)}`} onClick={() => run(async () => { await remove(`${base}/results/${one.id}/clarified`); await reload() })}>
                    {t.risks.notClarified}
                  </Button>
                </div>
              )}
            </div>
          ))}
          {earlier && (
            <p className="mt-1 max-w-[64ch] whitespace-pre-line break-words">
              {t.risks.clarifiedBefore(`${values.name(earlier)} ${values.withUnit(earlier)}`, values.when(earlier), date(earlier.clarified!.date))} {earlier.clarified!.note}
            </p>
          )}
          {left.length > 0 && said.length > 0 && <p className="mt-1 max-w-[64ch]">{t.risks.clarifyLeft(list(left.map(values.name)))}</p>}
          {canEdit && left.length > 0 && (
            <>
              <p className="mt-1 max-w-[64ch] text-[13px] text-quiet">{t.risks.clarifyHelp}</p>
              <Button className="mt-2" onClick={() => setClarifying(left)}>{t.risks.clarify}</Button>
            </>
          )}
          {settled && <p className="mt-2 max-w-[64ch] text-[13px] text-quiet">{t.risks.comesBack}</p>}
        </section>
      )}

      {isBmiRisk(risk) && (risk.clarified || canEdit) && <ClarifiedBmi risk={risk} />}

      {!settled && (risk.discussed || canEdit) && (
        <section className="mt-5">
          <h3 className="font-semibold">{t.risks.discussion}</h3>
          {risk.discussed ? (
            <>
              <p className="mt-1">{t.risks.discussedOn(date(risk.discussed.date), risk.discussed.by)}</p>
              {risk.discussed.note && <p className="mt-1 max-w-[64ch] whitespace-pre-line">{risk.discussed.note}</p>}
              <p className="mt-1 text-[13px] text-quiet">{canBeClarified(risk) ? t.risks.staysUntil : t.risks.stays}</p>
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
      <Message text={marking || clarifying ? null : error} />
      </div>
      </div>
      {clarifying && <ClarifyDialog discussed={risk.discussed} results={clarifying} onClose={() => setClarifying(null)} />}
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
    </div>
  )
}

/** The BMI is worked out again with every weight, so the note belongs to the risk and not to a value. */
function ClarifiedBmi(props: { risk: Risk }) {
  const { t, date, number } = useWords()
  const { base, canEdit, reload } = usePerson()
  const { busy, error, run } = useAction()
  const [open, setOpen] = useState(false)
  const { risk } = props
  const { clarified } = risk
  const words = t.weight.clarified
  const path = `${base}/risks/${encodeURIComponent(risk.key)}/clarified`
  const counts = clarified !== null && clarified.open_again === null
  const at = clarified ? words.at(`${number(clarified.value)} ${clarified.unit}`, number(clarified.bmi)) : ''
  return (
    <section className="mt-5">
      <h3 className="font-semibold">{t.risks.clarified}</h3>
      {clarified && (
        <>
          <p className="mt-1">{counts ? t.risks.clarifiedOn(date(clarified.date), clarified.by) : words.before(date(clarified.date))} {at}</p>
          <p className="max-w-[64ch] whitespace-pre-line break-words">{clarified.note}</p>
          <p className="mt-1 max-w-[64ch] text-[13px] text-quiet">{clarified.open_again ? words.openAgain[clarified.open_again] : words.comesBack(clarified.next)}</p>
        </>
      )}
      {canEdit && !counts && <p className="mt-1 max-w-[64ch] text-[13px] text-quiet">{words.help}</p>}
      {canEdit && (
        <div className="mt-2 flex flex-wrap items-center gap-x-5">
          <Button onClick={() => setOpen(true)}>{counts ? t.common.change : t.risks.clarify}</Button>
          {counts && (
            <Button look="link" disabled={busy} onClick={() => run(async () => { await remove(path); await reload() })}>
              {t.risks.notClarified}
            </Button>
          )}
        </div>
      )}
      <Message text={open ? null : error} />
      {open && (
        <NoteDialog
          title={t.risks.clarify}
          text={counts ? words.comesBack(clarified.next) : words.text}
          label={t.risks.reason}
          help={words.reasonHelp}
          required
          start={counts ? clarified : risk.discussed}
          onClose={() => setOpen(false)}
          onSave={async (body) => {
            await put(path, body)
            await reload()
          }}
        />
      )}
    </section>
  )
}

/** What a doctor said about the newest results behind a risk, and about an older one. */
function useClarified(risk: Risk) {
  const { everything } = usePerson()
  const behind = risk.to_clarify.flatMap((id) => everything.results.find((one) => one.id === id) ?? [])
  const left = behind.filter((one) => !one.clarified)
  const earlier = everything.results.findLast((one) =>
    one.used && one.clarified && !risk.to_clarify.includes(one.id) && left.some((other) => other.marker_id === one.marker_id))
  return { said: behind.filter((one) => one.clarified), left, earlier }
}

export const today = () => new Date().toLocaleDateString('sv')

export function MarkDialog(props: {
  risk: Risk
  start?: { date: string | null; note: string }
  onClose: () => void
  onSave: (body: { date: string; note: string }) => Promise<void>
}) {
  const { t } = useWords()
  return (
    <NoteDialog
      title={t.risks.mark}
      text={canBeClarified(props.risk) ? t.risks.staysUntil : t.risks.stays}
      label={t.values.note}
      help={t.risks.noteHelp}
      start={props.start ?? props.risk.discussed}
      onClose={props.onClose}
      onSave={props.onSave}
    />
  )
}

function NoteDialog(props: {
  title: string
  text: string
  label: string
  help: string
  required?: boolean
  start: { date: string | null; note: string } | null
  onClose: () => void
  onSave: (body: { date: string; note: string }) => Promise<void>
}) {
  const { t } = useWords()
  const { busy, error, run } = useAction()
  const [day, setDay] = useState(props.start?.date ?? today())
  const [note, setNote] = useState(props.start?.note ?? '')
  return (
    <FormDialog
      open
      onClose={props.onClose}
      title={props.title}
      text={props.text}
      button={t.common.save}
      busy={busy}
      error={error}
      onSubmit={async () => {
        if (await run(() => props.onSave({ date: day, note }))) props.onClose()
      }}
    >
      <TextField label={t.values.date} type="date" required max={today()} value={day} onChange={(event) => setDay(event.target.value)} />
      <TextField label={props.label} help={props.help} required={props.required} maxLength={500} value={note} onChange={(event) => setNote(event.target.value)} />
    </FormDialog>
  )
}

/** Only for the results that are chosen. A new result has to be looked at again. */
export function ClarifyDialog(props: {
  results: Result[]
  discussed?: Risk['discussed']
  note?: string
  onSaved?: (chosen: string[]) => Promise<void>
  onClose: () => void
}) {
  const { t } = useWords()
  const { base, reload } = usePerson()
  const values = useValues()
  const { busy, error, run } = useAction()
  const { results, discussed } = props
  const [chosen, setChosen] = useState(results.length === 1 ? [results[0]!.id] : [])
  const [seen, setSeen] = useState(false)
  const picked = results.filter((one) => chosen.includes(one.id))
  const from = picked.reduce((day, one) => (one.date > day ? one.date : day), '')
  // What was noted as discussed need not be typed again, unless it was about an older value.
  const newest = results.reduce((day, one) => (one.date > day ? one.date : day), '')
  const known = results.length === 1 && results[0]!.clarified
    || (discussed && discussed.date >= newest ? discussed : null)
  const [day, setDay] = useState(known?.date ?? today())
  const [note, setNote] = useState(props.note ?? known?.note ?? '')
  const urgent = picked.some((one) => one.act_soon)
  return (
    <FormDialog
      open
      onClose={props.onClose}
      title={t.risks.clarify}
      text={t.risks.clarifyText}
      button={t.common.save}
      busy={busy || !picked.length || (urgent && !seen)}
      error={error}
      onSubmit={async () => {
        const done = await run(async () => {
          for (const one of picked) await put(`${base}/results/${one.id}/clarified`, { date: day, note, confirmed: seen })
          await props.onSaved?.(picked.map((one) => one.id))
          await reload()
        })
        if (done) props.onClose()
      }}
    >
      {results.length === 1 ? (
        <p>{values.name(results[0]!)} <strong className="font-semibold">{values.withUnit(results[0]!)}</strong>, {values.when(results[0]!)}</p>
      ) : (
        <fieldset>
          <legend className="font-medium">{t.risks.clarifyWhich}</legend>
          {results.map((one) => (
            <Check
              key={one.id}
              label={`${values.name(one)} ${values.withUnit(one)}, ${values.when(one)}`}
              checked={chosen.includes(one.id)}
              onChange={(on) => setChosen(on ? [...chosen, one.id] : chosen.filter((id) => id !== one.id))}
            />
          ))}
        </fieldset>
      )}
      <TextField label={t.values.date} type="date" required min={from || undefined} max={today()} value={day} onChange={(event) => setDay(event.target.value)} />
      <TextField label={t.risks.reason} help={t.risks.reasonHelp} required maxLength={500} value={note} onChange={(event) => setNote(event.target.value)} />
      {urgent && <Check label={t.risks.doctorKnows} help={t.risks.doctorKnowsHelp} checked={seen} onChange={setSeen} />}
    </FormDialog>
  )
}
