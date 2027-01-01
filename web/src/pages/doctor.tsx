import { Fragment, type ReactNode, useMemo, useState } from 'react'
import { type Connection, type Finding, type GlucoseSummary, isIncomplete, type Medication, type PressureSummary, type Result, type Risk, type SavedText, type TextSet, type Urgency, type WeightSummary } from '../api'
import type { AreaId } from '../BodyMap'
import { Cited, GeneralNote } from '../cited'
import { NamesInLanguage, useLoad, usePerson } from '../data'
import { InLanguage, type Language, useWords } from '../i18n'
import { isStopped, isTaken, useMedicationWords } from '../medication'
import { SCROLL } from '../scroll'
import { age } from '../Shell'
import { Button, Field, LinkButton, PageTitle, SelectField } from '../ui'
import { byUnit, isHomeGlucose, isOff, rowKey, series, StateIcon, statusSign, URGENCY_STATE, useValues } from '../values'
import { GlucosePaperCharts, PressurePaperChart, WeightPaperChart } from './doctor-charts'
import { Check } from './model'
import { pair } from './readings'
import { isGlucoseRisk, isWeightRisk, today, useRiskWords } from './risks'

const SECTIONS = ['profile', 'medication', 'pressure', 'glucose', 'weight', 'findings', 'notes', 'fine', 'table'] as const
type Section = (typeof SECTIONS)[number] | 'pressureChart' | 'glucoseChart' | 'weightChart' | 'medicationOld' | 'old'
const URGENCIES: Urgency[] = ['act', 'discuss', 'watch']
const BEFORE = 3

const isOld = (one: Risk) => one.kind === 'missing'

/** The markers behind a point. */
function useKeys() {
  const { everything } = usePerson()
  const lines = useMemo(() => series(everything.results), [everything])
  const keysOf = (risk: Risk) => {
    const about = everything.results.filter((one) => risk.results.includes(one.id))
    return [...new Set([...about.map(rowKey), ...risk.markers])].filter((key) => lines.has(key))
  }
  return { lines, keysOf }
}

/** What an idea of the language model names: [1] is the first of the results and findings `behind` it. */
const sourcesOf = (one: Connection, behind: string[]) =>
  [...new Set([...`${one.explanation} ${one.fits} ${one.against} ${one.clarify}`.matchAll(/\[(\d+(?:, ?\d+)*)\]/g)]
    .flatMap((found) => found[1]!.split(',').map(Number)))]
    .flatMap((place) => behind[place - 1] ?? [])

/** An average that is no longer the newest one has only its id left, which still names the marker. */
const markerOf = (id: string) =>
  id.startsWith('average:') ? id.split(':')[1] : id.startsWith('glucose:') ? `glucose_home_${id.split(':')[1]}` : undefined

type Idea = { key: string; idea: Connection; sources: string[] }

/** What to leave out, and the report as it will be printed. The browser makes the PDF. */
export function DoctorReport() {
  const { t, language: own } = useWords()
  const { everything, reports, person, base, text, to } = usePerson()
  const { title } = useRiskWords()
  const { lines, keysOf } = useKeys()
  const newest = [...lines.values()].map((line) => line.at(-1)!)
  const [language, setLanguage] = useState<Language>(own)
  const [chosen, setChosen] = useState<Partial<Record<Section, boolean>>>({})
  const flagged = everything.risks.filter((one) => !isOld(one))
  // Short at first: what the rules flag, and what every practice asks for.
  const sections: Record<Section, boolean> = {
    profile: true, medication: true, medicationOld: false, pressure: true, findings: false, notes: false, fine: false, table: false, old: false,
    glucose: flagged.some((one) => isGlucoseRisk(one) || keysOf(one).some(isHomeGlucose)),
    weight: flagged.some(isWeightRisk),
    pressureChart: false, glucoseChart: false, weightChart: false,
    ...chosen,
  }
  const choose = (one: Section, on: boolean) => setChosen({ ...chosen, [one]: on })
  const [without, setWithout] = useState<string[]>([])
  const [picked, setPicked] = useState<string[]>([])
  const [questions, setQuestions] = useState('')
  const { data: pressure } = useLoad<PressureSummary>(everything.readings > 0 ? `${base}/readings` : null)
  const { data: glucose } = useLoad<GlucoseSummary>(everything.glucose_readings > 0 ? `${base}/glucose` : null)
  const { data: weight } = useLoad<WeightSummary>(everything.weight_readings > 0 || person.weight_kg !== null ? `${base}/weight` : null)
  // The analysis is written in one language. The one of the report comes first.
  const { data: others } = useLoad<TextSet>(language === own ? null : `${base}/texts?language=${language}`)
  const other = others?.texts.find((one) => one.kind === 'holistic')
  const analysis = (language !== own && other) || text('holistic', '')
  const open = reports.filter(isIncomplete).length
  const d = t.doctor
  const possible = SECTIONS.filter((one) =>
    one === 'profile' ? person.context !== '' : one === 'medication' ? everything.medications.length > 0
    : one === 'pressure' ? everything.readings > 0
    : one === 'glucose' ? everything.glucose_readings > 0
    : one === 'weight' ? everything.weight_readings > 0 || person.weight_kg !== null
    : one === 'findings' ? everything.findings.length > 0
    : one === 'notes' ? [...everything.findings, ...newest].some((one) => one.note) : true)
  const more: Partial<Record<Section, Section | false>> = {
    medication: everything.medications.some((one) => !isTaken(one)) && 'medicationOld',
    pressure: !!pressure?.simple && 'pressureChart',
    glucose: !!glucose?.courses.some((one) => one.simple) && 'glucoseChart',
    weight: !!weight?.simple && 'weightChart',
  }
  const all = [...everything.risks, ...everything.settled]
  const old = all.filter(isOld)
  const main = all.filter((one) => !isOld(one))
  const hidden = all.filter((one) => without.includes(one.key))
  // An idea must not tell what was left out.
  const secret = new Set([...hidden.flatMap(keysOf), ...hidden.flatMap((one) => (one.kind === 'readings' ? one.markers : []))])
  const isSecret = (id: string) => {
    if (id.startsWith('finding:')) return hidden.some((one) => `finding:${one.finding}` === id)
    const result = everything.results.find((one) => one.id === id)
    const marker = result ? rowKey(result) : markerOf(id)
    return marker !== undefined && secret.has(marker)
  }
  const ideas: Idea[] = (analysis?.content.connections ?? []).map((idea, index) => ({
    key: `${analysis!.created_at} ${index}`, idea, sources: sourcesOf(idea, analysis!.content.behind ?? []),
  }))
  const blocked = (one: Idea) => one.sources.some(isSecret)
  const toggle = (one: Risk) => (
    <Check
      key={one.key}
      label={title(one)}
      checked={!without.includes(one.key)}
      onChange={(on) => setWithout(on ? without.filter((key) => key !== one.key) : [...without, one.key])}
    />
  )
  return (
    <>
      <div className="print:hidden">
        <LinkButton to={to('overview')} state={SCROLL.back}>{t.overview.back}</LinkButton>
        <PageTitle>{d.title}</PageTitle>
        <p className="mt-2 max-w-[72ch] text-quiet">{d.intro}</p>
        {open > 0 && <p className="mt-1 max-w-[72ch]">{d.open(open)}</p>}
      </div>
      <div className="mt-6 flex flex-wrap items-start gap-x-10 gap-y-7 print:mt-0 print:block">
        <section aria-label={d.options} className="grid min-w-0 flex-[1_1_280px] gap-5 print:hidden">
          <div>
            <Button look="primary" onClick={() => print()}>{d.print}</Button>
            <p className="mt-1.5 text-[13px] text-quiet">{d.printHelp}</p>
          </div>
          <SelectField
            label={d.language}
            value={language}
            onPick={setLanguage}
            options={(['de', 'en'] as const).map((one) => [one, d.languages[one]] as const)}
          />
          <Field label={d.questions} help={d.questionsHelp}>
            {(link) => <textarea {...link} rows={4} maxLength={2000} className="field py-2" value={questions} onChange={(event) => setQuestions(event.target.value)} />}
          </Field>
          <fieldset>
            <legend className="font-semibold">{d.options}</legend>
            {possible.map((one) => {
              const chart = more[one]
              return (
                <Fragment key={one}>
                  <Check
                    label={d.sections[one]}
                    help={one === 'table' ? d.tableHelp : one === 'fine' ? d.fineHelp : undefined}
                    checked={sections[one]}
                    onChange={(on) => choose(one, on)}
                  />
                  {chart && sections[one] && (
                    <div className="pl-8">
                      <Check
                        label={d[chart as 'pressureChart' | 'glucoseChart' | 'weightChart' | 'medicationOld']}
                        checked={sections[chart]}
                        onChange={(on) => choose(chart, on)}
                      />
                    </div>
                  )}
                </Fragment>
              )
            })}
            {old.length > 0 && (
              <>
                <Check label={d.old} help={d.oldHelp} checked={sections.old} onChange={(on) => choose('old', on)} />
                {sections.old && <div className="pl-8">{old.map(toggle)}</div>}
              </>
            )}
          </fieldset>
          {main.length > 0 && (
            <fieldset>
              <legend className="font-semibold">{d.points}</legend>
              <p className="text-[13px] text-quiet">{d.pointsHelp}</p>
              {main.map(toggle)}
            </fieldset>
          )}
          {(everything.results.length > 0 || everything.findings.length > 0) && (
            <fieldset>
              <legend className="font-semibold">{d.ideas}</legend>
              {!analysis && <p className="text-[13px] text-quiet">{d.ideasNone}</p>}
              {analysis && <p className="text-[13px] text-quiet">{ideas.length ? d.ideasHelp : t.holistic.nothing}</p>}
              {analysis && ideas.length > 0 && analysis.outdated && <p className="mt-1 text-[13px]">{d.ideasOutdated}</p>}
              {analysis && ideas.length > 0 && language !== own && !other && <p className="mt-1 text-[13px]">{d.ideasLanguage(d.languages[own])}</p>}
              {ideas.map((one) => blocked(one) ? (
                <p key={one.key} className="py-2 pl-8 text-quiet">{one.idea.title}<span className="block text-[13px]">{d.ideasBlocked}</span></p>
              ) : (
                <Check
                  key={one.key}
                  label={one.idea.title}
                  help={t.holistic.certainty[one.idea.certainty]}
                  checked={picked.includes(one.key)}
                  onChange={(on) => setPicked(on ? [...picked, one.key] : picked.filter((key) => key !== one.key))}
                />
              ))}
              {!ideas.length && <LinkButton to={to('risks/holistic')}>{t.holistic.title}</LinkButton>}
            </fieldset>
          )}
        </section>
        <InLanguage language={language}>
          <NamesInLanguage>
            <Sheet
              language={language} sections={sections} without={without} questions={questions.trim()} label={d.paper}
              pressure={pressure} glucose={glucose} weight={weight} analysis={analysis} written={language !== own && other ? language : own}
              ideas={ideas.filter((one) => picked.includes(one.key) && !blocked(one))}
            />
          </NamesInLanguage>
        </InLanguage>
      </div>
    </>
  )
}

type SheetProps = {
  language: Language
  sections: Record<Section, boolean>
  without: string[]
  questions: string
  label: string
  pressure: PressureSummary | null
  glucose: GlucoseSummary | null
  weight: WeightSummary | null
  analysis: SavedText | undefined
  /** The language of the analysis. */
  written: Language
  ideas: Idea[]
}

function Sheet(props: SheetProps) {
  const { t, date, list } = useWords()
  const { person, everything, reports } = usePerson()
  const values = useValues()
  const { areaName } = useRiskWords()
  const { sections, without, questions } = props
  const d = t.doctor
  const hidden = [...everything.risks, ...everything.settled].filter((one) => without.includes(one.key))
  const shown = everything.risks.filter((one) => !isOld(one) && !without.includes(one.key))
  const { lines, keysOf } = useKeys()
  // Left out means left out everywhere, and not only among the main points.
  const secret = new Set(hidden.flatMap(keysOf))
  const covered = new Set(shown.flatMap(keysOf))
  const points = shown.map((one) => ({ risk: one, keys: keysOf(one).filter((key) => !secret.has(key)), known: new Set<string>() }))
  // A value that belongs to several points is only explained at the first one.
  const told = new Set<string>()
  for (const urgency of URGENCIES)
    for (const one of points.filter((point) => point.risk.urgency === urgency)) {
      one.known = new Set(one.keys.filter((key) => told.has(key)))
      one.keys.forEach((key) => told.add(key))
    }
  // Old values have their own part, or are in no part at all.
  const late = everything.risks.filter(isOld)
  const stale = new Set(late.flatMap(keysOf).filter((key) => !covered.has(key)))
  const old = sections.old
    ? late.filter((one) => !without.includes(one.key))
      .map((risk) => ({ risk, items: keysOf(risk).filter((key) => stale.has(key) && !secret.has(key)).map((key) => ({ key, one: lines.get(key)!.at(-1)! })) }))
      .filter(({ items }) => items.length > 0)
    : []
  const current = [...lines]
    .filter(([key, line]) => !secret.has(key) && !stale.has(key) && !line.at(-1)!.average)
    .map(([key, line]) => ({ key, one: line.at(-1)! }))
  // What a doctor has explained is no main point any more, but the next doctor should see it.
  const clarified = current.filter(({ key, one }) => one.clarified && !covered.has(key))
  const bmi = everything.settled.filter((one) => one.clarified && !without.includes(one.key))
  const fine = current.filter(({ key, one }) => !covered.has(key) && !one.clarified && (one.harmless || one.status === 'within' || one.status === 'expected'))
  const outside = current.filter(({ key, one }) => isOff(one.status) && !one.harmless && !one.clarified && !covered.has(key))
  const unknown = current.filter(({ key, one }) => one.status === 'unknown' && !one.clarified && !covered.has(key))
  const aboutRisk = new Set(everything.risks.map((one) => one.finding))
  const findings = everything.findings
    .filter((one) => !aboutRisk.has(one.id))
    .sort((a, b) => b.date.localeCompare(a.date))
  const newest = current.reduce((day, { one }) => (one.date > day ? one.date : day), '')
  const used = reports.filter((one) => one.imported_at && one.date).sort((a, b) => a.date!.localeCompare(b.date!))
  const labs = [...new Set(used.map((one) => one.lab).filter(Boolean))]
  const hasWeight = (everything.weight_readings > 0 || person.weight_kg !== null) && !hidden.some(isWeightRisk)
  const weightFact = !hasWeight ? null : props.weight?.newest
    ? `${values.plain(props.weight.newest.value)} ${props.weight.newest.unit}`
    : props.weight?.fallback_kg != null
      ? `${values.plain(props.weight.fallback_kg)} kg, ${t.weight.undated}`
      : null
  const showPressure = sections.pressure && everything.readings > 0 &&
    !hidden.some((one) => (one.kind === 'readings' && !isGlucoseRisk(one) && !isWeightRisk(one)) ||
      keysOf(one).some((key) => lines.get(key)!.at(-1)!.average && !isHomeGlucose(key)))
  const hasGlucose = everything.glucose_readings > 0 &&
    !hidden.some((one) => isGlucoseRisk(one) || keysOf(one).some(isHomeGlucose))
  // Only parts that are not ticked at first. Who takes out another one has a reason, and points that were left out stay unnamed.
  const earlier = everything.medications.filter((one) => !isTaken(one))
  const leftOut = [
    sections.medication && earlier.length > 0 && !sections.medicationOld && d.left.medicationOld,
    hasGlucose && !sections.glucose && d.left.glucose,
    hasWeight && everything.weight_readings > 0 && !sections.weight && d.left.weight,
    findings.length > 0 && !sections.findings && d.left.findings,
    [...current.map(({ one }) => one), ...everything.findings.filter((one) => !hidden.some((risk) => risk.finding === one.id))].some((one) => one.note) && !sections.notes && d.left.notes,
    fine.length > 0 && !sections.fine && !sections.table && d.left.fine,
    unknown.length > 0 && !sections.fine && !sections.table && d.left.unknown,
  ].filter((one) => one !== false)
  const facts = [
    person.birth_date && d.born(date(person.birth_date), age(person.birth_date)),
    person.sex && t.people.sexes[person.sex].toLowerCase(),
    person.height_cm !== null && `${values.plain(person.height_cm)} cm`,
    weightFact,
  ].filter(Boolean).join(', ')
  return (
    <article
      lang={props.language}
      aria-label={props.label}
      className="sheet @container min-w-0 max-w-[820px] flex-[3_1_min(560px,100%)] rounded-lg border border-line bg-bg px-[clamp(16px,4vw,44px)] py-[clamp(20px,4vw,40px)] text-[14px] text-text print:max-w-none print:border-0 print:p-0 print:text-[12px]"
    >
      <header className="flex flex-wrap items-end justify-between gap-x-8 gap-y-1 border-b-2 border-text pb-4">
        <div className="min-w-0">
          <p className="text-[0.930em] text-quiet">{d.heading}</p>
          <h2 className="text-[1.800em] leading-tight font-semibold tracking-tight break-words">{person.name}</h2>
          <p className="mt-0.5">{facts}</p>
        </div>
        <p className="text-quiet">{d.made(date(today()))}</p>
      </header>

      {sections.profile && person.context && (
        <Part title={d.context}><p className="whitespace-pre-line">{person.context}</p></Part>
      )}
      {sections.medication && everything.medications.length > 0 && (
        <MedicationPart medications={everything.medications} earlier={sections.medicationOld} />
      )}
      {questions && <Part title={d.asked}><p className="whitespace-pre-line">{questions}</p></Part>}

      {/* If all of them were left out, "nothing found" would be wrong. */}
      {(points.length > 0 || !everything.risks.some((one) => !isOld(one))) && (
        <Part title={d.main}>
          {!points.length && <p>{d.none}</p>}
          {URGENCIES.map((urgency) => {
            const mine = points.filter((one) => one.risk.urgency === urgency)
            if (!mine.length) return null
            return (
              <section key={urgency} className="mt-5 first:mt-0 print:not-first:mt-3">
                <h4 className="flex items-center gap-2 border-b border-edge pb-1.5 font-semibold break-after-avoid">
                  <StateIcon state={URGENCY_STATE[urgency]} size={16} />
                  {d.urgency[urgency]}
                  <span className="font-normal text-quiet">({mine.length})</span>
                </h4>
                <ul>{mine.map(({ risk, keys, known }) => <Point key={risk.key} risk={risk} known={known} notes={sections.notes} lines={keys.map((key) => lines.get(key)!)} />)}</ul>
              </section>
            )
          })}
        </Part>
      )}

      {(clarified.length > 0 || bmi.length > 0) && (
        <Part title={d.clarified}>
          <div className="grid gap-2.5">{bmi.map((one) => <ClarifiedBmi key={one.key} risk={one} />)}{clarified.map(({ key }) => byUnit(lines.get(key)!).map((part, index) => <Values key={`${key} ${index}`} line={part} short={false} notes={sections.notes} />))}</div>
        </Part>
      )}

      {showPressure && props.pressure && <PressurePart data={props.pressure} chart={sections.pressureChart} />}
      {sections.glucose && hasGlucose && props.glucose && <GlucosePart data={props.glucose} chart={sections.glucoseChart} />}
      {sections.weight && hasWeight && props.weight && <WeightPart data={props.weight} chart={sections.weightChart} />}

      {outside.length > 0 && (
        <Part title={d.outside} text={d.outsideText}>
          <ul className="grid gap-1">
            {outside.map(({ key, one }) => (
              <li key={key}>
                {values.name(one)} <strong className="font-semibold">{values.withUnit(one)}</strong> {statusSign(one.status)}{' '}
                <span className="text-quiet">({values.range(one.range)}; {values.when(one)})</span>
                {sections.notes && <NoteLine note={one.note} />}
              </li>
            ))}
          </ul>
        </Part>
      )}

      {sections.findings && findings.length > 0 && (
        <Part title={d.findings}>
          <ul className="grid gap-1">{findings.map((one) => <FindingLine key={one.id} finding={one} notes={sections.notes} />)}</ul>
        </Part>
      )}

      {props.ideas.length > 0 && props.analysis && (
        <Ideas ideas={props.ideas} analysis={props.analysis} written={props.written} />
      )}

      {old.length > 0 && (
        <Part title={d.oldTitle} text={d.oldText}>
          <Rows>{old.map(({ risk, items }) => <Compact key={risk.key} area={areaName(risk.area)} items={items} newest="" />)}</Rows>
        </Part>
      )}

      {sections.fine && fine.length > 0 && (
        <Part title={d.fine} text={d.fineText(date(newest))}>
          <ByArea items={fine} newest={newest} />
          {unknown.length > 0 && (
            <>
              <h4 className="mt-4 mb-1 font-semibold break-after-avoid">{d.unknown}</h4>
              <ByArea items={unknown} newest={newest} />
            </>
          )}
        </Part>
      )}

      {sections.table && current.length > 0 && <Table items={current} />}

      <footer className="mt-8 print:mt-5 grid gap-1 border-t border-line pt-3 text-[0.860em] text-quiet">
        {used.length > 0 && <p>{d.sources(used.length, date(used[0]!.date!), date(used.at(-1)!.date!), list(labs))}</p>}
        {leftOut.length > 0 && <p>{d.leftOut(list(leftOut))}</p>}
        {!sections.old && stale.size > 0 && <p>{d.oldOut}</p>}
        {(everything.results.some((one) => one.ai && one.used) || everything.findings.some((one) => one.ai)) && <p>{d.aiNote}</p>}
        {everything.results.some((one) => one.original && one.used) && <p>{d.unitNote}</p>}
        <p>{d.note}</p>
      </footer>
    </article>
  )
}

function Part(props: { title: string; text?: string; children: ReactNode }) {
  return (
    <section className="mt-8 print:mt-5">
      <h3 className="text-[1.250em] leading-tight font-semibold tracking-tight break-after-avoid">{props.title}</h3>
      {props.text && <p className="mt-0.5 text-quiet break-after-avoid">{props.text}</p>}
      <div className="mt-2.5">{props.children}</div>
    </section>
  )
}

/** Why something is here, in the short words of a practice. */
function useWhy() {
  const { t, date, number } = useWords()
  const { knowledge, everything } = usePerson()
  const { why } = t.doctor
  const { rules } = knowledge.catalog
  return (one: Risk, average: boolean): string => {
    const due = everything.findings.find((finding) => finding.id === one.finding)?.due
    const reading = !one.detail ? ''
      : 'value' in one.detail ? `${number(one.detail.value)} ${one.detail.unit}`
      : `${pair({ ...one.detail, pulse: null })} mmHg`
    const day = one.detail ? date(one.detail.day) : ''
    switch (one.reason) {
      case 'obesity': return why.obesity(reading, day)
      case 'loss':
      case 'fast_loss': return why[one.reason](reading, day)
      case 'very_high': return why.very_high(one.detail?.count ?? 0, reading, day)
      case 'very_high_once': return why.very_high_once(reading, day)
      case 'recent': return why.recent(one.detail?.count ?? 0, reading)
      case 'glucose_low':
      case 'glucose_high': return why[one.reason](one.detail?.count ?? 0, reading, day)
      case 'glucose_low_once':
      case 'glucose_high_once': return why[one.reason](reading, day)
      case 'again': return (average ? why.pressureAgain : why.again)(rules.repeat_reports ?? 2)
      case 'once': return !average ? why.once : isHomeGlucose(one.markers[0] ?? null) ? why.glucoseOnce : why.pressureOnce
      case 'above':
      case 'below': return why.trend(rules.trend_reports ?? 3)
      case 'rise':
      case 'fall': return why.change
      case 'overdue':
      case 'due': return why[one.reason](due ? date(due) : '')
      default: return why[one.reason]
    }
  }
}

/** What the person noted about a value or a finding, if they want to take it along. */
function NoteLine(props: { note: string }) {
  const { t } = useWords()
  return props.note ? <span className="block whitespace-pre-line text-quiet">{t.doctor.ownNote(props.note)}</span> : null
}

function Point(props: { risk: Risk; lines: Result[][]; known: Set<string>; notes: boolean }) {
  const { t, date } = useWords()
  const { everything } = usePerson()
  const { title } = useRiskWords()
  const why = useWhy()
  const { risk, lines } = props
  const finding = everything.findings.find((one) => one.id === risk.finding)
  return (
    <li className="border-b border-line py-3 break-inside-avoid break-words last:border-0 print:py-2">
      <p>
        <strong className="mr-1 text-[1.070em] font-semibold">{title(risk)}</strong>{' '}
        <span className="text-quiet">
          {why(risk, lines.some((line) => line.at(-1)!.average !== null))}
          {risk.discussed && `; ${t.doctor.discussed(date(risk.discussed.date))}`}
        </span>
      </p>
      {risk.discussed?.note && <p className="mt-0.5 whitespace-pre-line">{t.doctor.discussedNote(risk.discussed.note)}</p>}
      {finding && <p className="mt-1"><q>{finding.quote || finding.title}</q> {finding.ai && `(${t.review.ai.sign}) `}<span className="text-quiet">({date(finding.date)})</span>{props.notes && <NoteLine note={finding.note} />}</p>}
      {lines.length > 0 && (
        <div className="mt-1.5 grid gap-1.5">
          {lines.flatMap((line) => byUnit(line).map((part, index) => (
            <Values key={`${rowKey(line[0]!)} ${index}`} line={part} short={props.known.has(rowKey(line[0]!))} notes={props.notes} />
          )))}
        </div>
      )}
    </li>
  )
}

/** The newest value, its range and day, and the ones before it. All stand below each other in columns. */
function Values(props: { line: Result[]; short: boolean; notes: boolean }) {
  const { t, date, day, month } = useWords()
  const values = useValues()
  const { line } = props
  const one = line.at(-1)!
  const source = one.range && one.range.source !== 'printed' ? ` (${t.doctor.ranges[one.range.source]})` : ''
  const before = line.slice(0, -1).filter((other) => other.date !== one.date).slice(-BEFORE).reverse()
  return (
    <div className="break-inside-avoid">
      <div className="grid gap-x-4 @lg:grid-cols-[minmax(0,3.9fr)_minmax(0,2.4fr)_minmax(0,5.4fr)_minmax(0,6.1fr)]">
        <p className="@lg:contents">
          <span className="min-w-0">{values.name(one)}</span>{' '}
          <span className="min-w-0"><strong className="font-semibold">{values.withUnit(one)}</strong> {statusSign(one.status)}</span>
        </p>
        <p className="min-w-0 text-quiet">
          {props.short ? t.doctor.above : <>{values.range(one.range)}{source}<span className="block">{one.average ? t.pressure.span(day(one.average.first), day(one.date)) : values.when(one)}</span></>}
        </p>
        <p className="min-w-0 text-quiet">
          {before.length > 0 && !props.short && <>{t.doctor.before} {before.map((other, index) => {
            const same = other.same?.unit === one.unit ? values.plain(Number(other.same!.value.toPrecision(4))) : null
            const shown = same ?? (other.unit === one.unit ? values.value(other) : values.withUnit(other))
            // `withUnit` has the mark already.
            const mark = other.ai && (same !== null || other.unit === one.unit) ? ` (${t.review.ai.sign})` : ''
            return (
              <Fragment key={other.id}>
                <span className="inline-block">{shown}{mark} ({month(other.date)}){index < before.length - 1 && ','}</span>{' '}
              </Fragment>
            )
          })}</>}
        </p>
      </div>
      {props.notes && !props.short && <NoteLine note={one.note} />}
      {one.clarified && !props.short && (
        <p className="mt-0.5">{t.doctor.clarifiedOn(date(one.clarified.date))} {one.clarified.note}</p>
      )}
    </div>
  )
}

function ClarifiedBmi(props: { risk: Risk }) {
  const { t, date } = useWords()
  const why = useWhy()
  const { clarified } = props.risk
  return (
    <div className="break-inside-avoid break-words">
      <p>{why(props.risk, false)}</p>
      <p className="mt-0.5">{t.doctor.clarifiedOn(date(clarified!.date))} {clarified!.note}</p>
    </div>
  )
}

function FindingLine(props: { finding: Finding; notes: boolean }) {
  const { t, date } = useWords()
  const { finding } = props
  return (
    <li className="break-inside-avoid break-words">
      {finding.title} {finding.ai && `(${t.review.ai.sign}) `}<span className="text-quiet">({date(finding.date)})</span>
      {props.notes && <NoteLine note={finding.note} />}
    </li>
  )
}

/** What the person picked from the holistic analysis. The references become the values themselves. */
function Ideas(props: { ideas: Idea[]; analysis: SavedText; written: Language }) {
  const { t, date, month } = useWords()
  const { everything } = usePerson()
  const values = useValues()
  const plain = (text: string) => text.replace(/ ?\[\d+(?:, ?\d+)*\]/g, '')
  const name = (id: string) => {
    const one = everything.results.find((result) => result.id === id)
    if (one) return `${values.name(one)} ${values.withUnit(one)} (${month(one.date)})`
    const finding = everything.findings.find((found) => `finding:${found.id}` === id)
    return finding ? `${finding.title} (${date(finding.date)})` : null
  }
  return (
    <Part title={t.doctor.ideasTitle} text={`${t.doctor.ideasNote(date(props.analysis.created_at))}${props.analysis.outdated ? ` ${t.doctor.ideasOutdated}` : ''}`}>
      <ul>
        {props.ideas.map(({ key, idea, sources }) => {
          const named = sources.map(name).filter((one) => one !== null)
          return (
            <li key={key} className="border-b border-line py-3 break-inside-avoid break-words first:pt-0 last:border-0">
              <p>
                <strong lang={props.written} className="mr-1 text-[1.070em] font-semibold">{idea.title}</strong>{' '}
                <span className="text-quiet">{t.holistic.certainty[idea.certainty]}</span>
              </p>
              <div lang={props.written}><Cited text={plain(idea.explanation)} className="mt-1" /></div>
              <dl className="mt-1.5 grid gap-x-4 gap-y-1 @lg:grid-cols-[minmax(0,1fr)_minmax(0,4fr)]">
                {(['fits', 'against', 'clarify'] as const).map((part) => (
                  <Fragment key={part}>
                    <dt className="text-quiet">{t.holistic[part]}</dt>
                    <dd lang={props.written}><Cited text={plain(idea[part])} /></dd>
                  </Fragment>
                ))}
              </dl>
              {named.length > 0 && <p className="mt-1.5 text-quiet">{t.doctor.basedOn(named.join(' · '))}</p>}
            </li>
          )
        })}
      </ul>
      <div className="[&_p]:text-[0.920em]">
        <GeneralNote texts={props.ideas.flatMap(({ idea }) => [idea.explanation, idea.fits, idea.against, idea.clarify])} />
      </div>
    </Part>
  )
}

/** Each one with its dose, and how it came to it. */
function MedicationPart(props: { medications: Medication[]; earlier: boolean }) {
  const { t } = useWords()
  const { when, dose } = useMedicationWords()
  const m = t.medication
  const now = props.medications.filter(isTaken)
  const earlier = props.earlier ? props.medications.filter((one) => !isTaken(one)) : []
  const line = (one: Medication) => {
    const [last, ...before] = [...one.steps].reverse()
    const reason = last!.reason && `; ${last!.reason}`
    return (
      <div key={one.id} className="grid gap-x-4 py-1.5 break-inside-avoid break-words @lg:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
        <p><span className="font-medium">{one.name}</span>{one.substance && <span className="text-quiet"> ({one.substance})</span>}</p>
        <div className="min-w-0">
          <p>{isStopped(last!) ? m.until(when(last!)) : <><strong className="font-semibold">{dose(last!)}</strong>, {m.since(when(last!))}</>}{reason}</p>
          {before.length > 0 && (
            <p className="text-quiet">{t.doctor.before} {before.slice(0, BEFORE).map((step) => `${dose(step)} (${[m.from(when(step)), step.reason].filter(Boolean).join('; ')})`).join(', ')}</p>
          )}
        </div>
      </div>
    )
  }
  return (
    <Part title={m.title} text={t.doctor.medicationNote}>
      {now.length ? <Rows>{now.map(line)}</Rows> : <p>{t.doctor.medicationNone}</p>}
      {earlier.length > 0 && (
        <>
          <h4 className="mt-4 mb-1 font-semibold break-after-avoid">{m.earlier}</h4>
          <Rows>{earlier.map(line)}</Rows>
        </>
      )}
    </Part>
  )
}

function GlucosePart(props: { data: GlucoseSummary; chart: boolean }) {
  const { t, date, number } = useWords()
  const { knowledge } = usePerson()
  const { averages, courses } = props.data
  const drawn = props.chart && courses.some((one) => one.simple)
  if (!averages.length && !drawn) return null
  return (
    <Part title={t.doctor.glucose} text={averages.length ? t.doctor.glucosePeriod : undefined}>
      <ul className="grid gap-1">
        {averages.map((one) => (
          <li key={one.id}>
            {knowledge.marker(one.marker_id)}:{' '}
            <strong className="font-semibold">{number(one.value)} {one.unit}</strong>{' '}
            <span className="text-quiet">
              ({date(one.first)} – {date(one.date)}; {t.glucose.readings(one.readings, one.days)})
            </span>
          </li>
        ))}
      </ul>
      {drawn && <GlucosePaperCharts courses={courses} />}
    </Part>
  )
}

function WeightPart(props: { data: WeightSummary; chart: boolean }) {
  const { t, date, number } = useWords()
  const { data } = props
  const drawn = props.chart && data.simple !== null
  if (!data.newest && data.fallback_kg === null) return null
  return (
    <Part title={t.doctor.weight} text={data.count > 0 ? `${t.doctor.weightPeriod}${drawn ? ` ${t.doctor.weightChartUnit}` : ''}` : undefined}>
      <ul className="grid gap-1">
        {data.newest ? (
          <li>
            {t.weight.name}: <strong className="font-semibold">{number(data.newest.value)} {data.newest.unit}</strong>{' '}
            <span className="text-quiet">({date(data.newest.day)}{data.newest.time ? `, ${data.newest.time}` : ''})</span>
          </li>
        ) : <li>{t.weight.profileFallback(number(data.fallback_kg!))}</li>}
        {data.bmi && (
          <li>
            {t.weight.bmi}: <strong className="font-semibold">{number(data.bmi.value)}</strong>
            {data.bmi.category && <> ({t.weight.categories[data.bmi.category]})</>}
            {data.bmi.fallback && <span className="text-quiet"> · {t.weight.undated}</span>}
          </li>
        )}
      </ul>
      {drawn && <WeightPaperChart data={data} />}
    </Part>
  )
}

function PressurePart(props: { data: PressureSummary; chart: boolean }) {
  const { t } = useWords()
  const { data } = props
  if (!data.periods.length) return null
  const d = t.doctor
  const { systolic, diastolic } = data.limits
  const limit = systolic?.high && diastolic?.high ? `${systolic.high}/${diastolic.high}` : ''
  const month = data.periods.find((one) => one.name === 'month')
  const periods = data.periods.filter((one) => one.name !== 'week')
  const drawn = props.chart && data.simple !== null
  return (
    <Part title={d.pressure}>
      <div className={`break-inside-avoid ${drawn ? 'grid items-start gap-x-8 gap-y-4 @lg:grid-cols-2' : ''}`}>
        <div>
          <ul className={`grid gap-x-8 gap-y-2 ${drawn ? '' : '@lg:grid-cols-2'}`}>
            {periods.map((one) => (
              <li key={one.name} className="break-inside-avoid">
                {d.periods[one.name as keyof typeof d.periods]}: <strong className="font-semibold">{pair(one.average)} mmHg</strong>
                {one.average.pulse !== null && `, ${d.pulse(one.average.pulse)}`}{' '}
                <span className="block text-quiet">
                  {d.pressureLine(one.readings, one.days, one.high, limit)}
                  {one === month && one.morning && one.evening && `; ${d.dayTimes(pair(one.morning), pair(one.evening))}`}
                </span>
              </li>
            ))}
          </ul>
          {data.irregular > 0 && <p className="mt-2">{d.irregular(data.irregular)}</p>}
        </div>
        {drawn && <PressurePaperChart data={data} />}
      </div>
    </Part>
  )
}

type Item = { key: string; one: Result }

function Compact(props: { items: Item[]; newest: string; area: string }) {
  const { month } = useWords()
  const values = useValues()
  return (
    <div className="grid gap-x-4 py-1.5 break-inside-avoid @lg:grid-cols-[minmax(0,1fr)_minmax(0,3fr)]">
      <p className="font-medium">{props.area}</p>
      <p className="min-w-0 break-words">{props.items.map(({ key, one }, index) => (
        <span key={key}>
          {index > 0 && ' · '}
          {values.name(one)} {values.withUnit(one)}{isOff(one.status) && ` ${statusSign(one.status)}`}
          {one.date !== props.newest && <span className="text-quiet"> ({month(one.date)})</span>}
        </span>
      ))}</p>
    </div>
  )
}

const Rows = (props: { children: ReactNode }) => <div className="divide-y divide-line">{props.children}</div>

function useAreas(items: Item[]): [name: string, items: Item[]][] {
  const { t } = useWords()
  const { knowledge } = usePerson()
  return knowledge.catalog.areas
    .map(({ id }): [string, Item[]] => [t.areas[id as AreaId] ?? knowledge.area(id), items.filter(({ one }) => one.area === id)])
    .filter(([, mine]) => mine.length > 0)
}

function ByArea(props: { items: Item[]; newest: string }) {
  return (
    <Rows>
      {useAreas(props.items).map(([name, mine]) => <Compact key={name} area={name} items={mine} newest={props.newest} />)}
    </Rows>
  )
}

function Table(props: { items: Item[] }) {
  const { t, day } = useWords()
  const values = useValues()
  const areas = useAreas(props.items)
  return (
    <section className="mt-8 break-before-page">
      <h3 className="mb-2 text-[1.250em] leading-tight font-semibold tracking-tight">{t.doctor.table}</h3>
      <div className="overflow-x-auto" tabIndex={0} role="region" aria-label={t.doctor.table}>
        <table className="w-full text-left tabular-nums">
          <thead className="text-quiet">
            <tr className="border-b border-edge">
              {[t.values.marker, t.values.value, t.values.range, t.values.date, t.doctor.assessment].map((one) => (
                <th key={one} scope="col" className="py-1 pr-3 font-medium">{one}</th>
              ))}
            </tr>
          </thead>
          {areas.map(([name, mine]) => (
            <tbody key={name}>
              <tr><th scope="colgroup" colSpan={5} className="pt-2 font-semibold">{name}</th></tr>
              {mine.map(({ key, one }) => (
                <tr key={key} className="border-b border-line break-inside-avoid align-top">
                  <td className="py-0.5 pr-3">{values.name(one)}</td>
                  <td className="py-0.5 pr-3">{values.withUnit(one)}</td>
                  <td className="py-0.5 pr-3">{one.range ? values.range(one.range) : '–'}</td>
                  <td className="py-0.5 pr-3 whitespace-nowrap">{day(one.date)}</td>
                  <td className="py-0.5">{one.status === 'unknown' ? t.values.status.unknown : values.status(one)}</td>
                </tr>
              ))}
            </tbody>
          ))}
        </table>
      </div>
    </section>
  )
}
