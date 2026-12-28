import { type ReactNode, useMemo, useState } from 'react'
import { type Finding, type GlucoseSummary, isIncomplete, type Pressure, type PressureSummary, type Result, type Risk, type Urgency } from '../api'
import type { AreaId } from '../BodyMap'
import { NamesInLanguage, useLoad, usePerson } from '../data'
import { InLanguage, type Language, useWords } from '../i18n'
import { age } from '../Shell'
import { Button, Field, LinkButton, PageTitle, SelectField } from '../ui'
import { byUnit, isHomeGlucose, isOff, rowKey, series, StateIcon, statusSign, URGENCY_STATE, useValues } from '../values'
import { Check } from './model'
import { isGlucoseRisk, today, useRiskWords } from './risks'

const SECTIONS = ['profile', 'pressure', 'glucose', 'findings', 'fine', 'table'] as const
type Section = (typeof SECTIONS)[number]
const URGENCIES: Urgency[] = ['act', 'discuss', 'watch']
const BEFORE = 3

/** What to leave out, and the report as it will be printed. The browser makes the PDF. */
export function DoctorReport() {
  const { t, language: own } = useWords()
  const { everything, reports, person, to } = usePerson()
  const { title } = useRiskWords()
  const [language, setLanguage] = useState<Language>(own)
  const [sections, setSections] = useState<Record<Section, boolean>>({
    profile: true, pressure: true, glucose: true, findings: true, fine: true, table: false,
  })
  const [without, setWithout] = useState<string[]>([])
  const [questions, setQuestions] = useState('')
  const open = reports.filter(isIncomplete).length
  const d = t.doctor
  const possible = SECTIONS.filter((one) =>
    one === 'profile' ? person.context !== '' : one === 'pressure' ? everything.readings > 0
    : one === 'glucose' ? everything.glucose_readings > 0
    : one === 'findings' ? everything.findings.length > 0 : true)
  return (
    <>
      <div className="print:hidden">
        <LinkButton to={to('overview')}>{t.nav.overview}</LinkButton>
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
            {possible.map((one) => (
              <Check
                key={one}
                label={d.sections[one]}
                help={one === 'table' ? d.tableHelp : undefined}
                checked={sections[one]}
                onChange={(on) => setSections({ ...sections, [one]: on })}
              />
            ))}
          </fieldset>
          {everything.risks.length + everything.settled.length > 0 && (
            <fieldset>
              <legend className="font-semibold">{d.points}</legend>
              <p className="text-[13px] text-quiet">{d.pointsHelp}</p>
              {[...everything.risks, ...everything.settled].map((one) => (
                <Check
                  key={one.key}
                  label={title(one)}
                  checked={!without.includes(one.key)}
                  onChange={(on) => setWithout(on ? without.filter((key) => key !== one.key) : [...without, one.key])}
                />
              ))}
            </fieldset>
          )}
        </section>
        <InLanguage language={language}>
          <NamesInLanguage>
            <Sheet language={language} sections={sections} without={without} questions={questions.trim()} label={d.paper} />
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
}

const pair = (one: Pressure) => `${one.systolic}/${one.diastolic}`

function Sheet(props: SheetProps) {
  const { t, date, list } = useWords()
  const { person, everything, reports, base } = usePerson()
  const values = useValues()
  const { sections, without, questions } = props
  const d = t.doctor
  const hidden = [...everything.risks, ...everything.settled].filter((one) => without.includes(one.key))
  const shown = everything.risks.filter((one) => !without.includes(one.key))
  const lines = useMemo(() => series(everything.results), [everything])
  const keysOf = (risk: Risk) => {
    const about = everything.results.filter((one) => risk.results.includes(one.id))
    return [...new Set([...about.map(rowKey), ...risk.markers])].filter((key) => lines.has(key))
  }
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
  const current = [...lines]
    .filter(([key, line]) => !secret.has(key) && !line.at(-1)!.average)
    .map(([key, line]) => ({ key, one: line.at(-1)! }))
  // What a doctor has explained is no main point any more, but the next doctor should see it.
  const clarified = current.filter(({ key, one }) => one.clarified && !covered.has(key))
  const fine = current.filter(({ key, one }) => !covered.has(key) && !one.clarified && ( one.harmless || one.status === 'within' || one.status === 'expected'))
  const outside = current.filter(({ key, one }) => isOff(one.status) && !one.harmless && !one.clarified && !covered.has(key))
  const unknown = current.filter(({ key, one }) => one.status === 'unknown' && !one.clarified && !covered.has(key))
  const aboutRisk = new Set(everything.risks.map((one) => one.finding))
  const findings = everything.findings
    .filter((one) => !aboutRisk.has(one.id))
    .sort((a, b) => b.date.localeCompare(a.date))
  const newest = current.reduce((day, { one }) => (one.date > day ? one.date : day), '')
  const used = reports.filter((one) => one.imported_at && one.date).sort((a, b) => a.date!.localeCompare(b.date!))
  const labs = [...new Set(used.map((one) => one.lab).filter(Boolean))]
  const showPressure = sections.pressure && everything.readings > 0 &&
    !hidden.some((one) => (one.kind === 'readings' && !isGlucoseRisk(one)) ||
      keysOf(one).some((key) => lines.get(key)!.at(-1)!.average && !isHomeGlucose(key)))
  const showGlucose = sections.glucose && everything.glucose_readings > 0 &&
    !hidden.some((one) => isGlucoseRisk(one) || keysOf(one).some(isHomeGlucose))
  const facts = [
    person.birth_date && d.born(date(person.birth_date), age(person.birth_date)),
    person.sex && t.people.sexes[person.sex].toLowerCase(),
    person.height_cm !== null && `${values.plain(person.height_cm)} cm`,
    person.weight_kg !== null && `${values.plain(person.weight_kg)} kg`,
  ].filter(Boolean).join(', ')
  return (
    <article
      lang={props.language}
      aria-label={props.label}
      className="sheet min-w-0 max-w-[820px] flex-[3_1_min(560px,100%)] rounded-lg border border-line bg-bg px-[clamp(16px,4vw,44px)] py-[clamp(20px,4vw,40px)] text-[14px] text-text print:max-w-none print:border-0 print:p-0 print:text-[11.500px]"
    >
      <header className="flex flex-wrap items-end justify-between gap-x-8 gap-y-1 border-b-2 border-text pb-3">
        <div className="min-w-0">
          <p className="text-[0.930em] text-quiet">{d.heading}</p>
          <h2 className="text-[1.600em] leading-tight font-semibold tracking-tight break-words">{person.name}</h2>
          <p>{facts}</p>
        </div>
        <p className="text-quiet">{d.made(date(today()))}</p>
      </header>

      {sections.profile && person.context && (
        <Part title={d.context}><p className="whitespace-pre-line">{person.context}</p></Part>
      )}
      {questions && <Part title={d.asked}><p className="whitespace-pre-line">{questions}</p></Part>}

      <Part title={d.main}>
        {!points.length && <p>{d.none}</p>}
        {URGENCIES.map((urgency) => {
          const mine = points.filter((one) => one.risk.urgency === urgency)
          if (!mine.length) return null
          return (
            <section key={urgency} className="mt-2.5 first:mt-0">
              <h4 className="flex items-center gap-1.5 font-semibold">
                <StateIcon state={URGENCY_STATE[urgency]} size={15} />
                {d.urgency[urgency]}
              </h4>
              <ul>{mine.map(({ risk, keys, known }) => <Point key={risk.key} risk={risk} known={known} lines={keys.map((key) => lines.get(key)!)} />)}</ul>
            </section>
          )
        })}
      </Part>

      {clarified.length > 0 && (
        <Part title={d.clarified}>
          <div>{clarified.map(({ key }) => byUnit(lines.get(key)!).map((part, index) => <Values key={`${key} ${index}`} line={part} short={false} />))}</div>
        </Part>
      )}

      {showPressure && <PressurePart base={base} />}
      {showGlucose && <GlucosePart base={base} />}

      {outside.length > 0 && (
        <Part title={d.outside}>
          <p className="text-quiet">{d.outsideText}</p>
          <ul>
            {outside.map(({ key, one }) => (
              <li key={key}>
                {values.name(one)} <strong className="font-semibold">{values.withUnit(one)}</strong> {statusSign(one.status)}{' '}
                <span className="text-quiet">({values.range(one.range)}; {values.when(one)})</span>
              </li>
            ))}
          </ul>
        </Part>
      )}

      {sections.findings && findings.length > 0 && (
        <Part title={d.findings}>
          <ul>{findings.map((one) => <FindingLine key={one.id} finding={one} />)}</ul>
        </Part>
      )}

      {sections.fine && fine.length > 0 && (
        <Part title={d.fine}>
          <p className="text-quiet">{d.fineText(date(newest))}</p>
          <ByArea items={fine} newest={newest} />
          {unknown.length > 0 && (
            <>
              <h4 className="mt-2 font-semibold">{d.unknown}</h4>
              <Compact items={unknown} newest={newest} />
            </>
          )}
        </Part>
      )}

      {sections.table && current.length > 0 && <Table items={current} />}

      <footer className="mt-5 border-t border-line pt-2 text-[0.860em] text-quiet">
        {used.length > 0 && <p>{d.sources(used.length, date(used[0]!.date!), date(used.at(-1)!.date!), list(labs))}</p>}
        {(everything.results.some((one) => one.ai && one.used) || everything.findings.some((one) => one.ai)) && <p>{d.aiNote}</p>}
        <p>{d.note}</p>
      </footer>
    </article>
  )
}

function Part(props: { title: string; children: ReactNode }) {
  return (
    <section className="mt-4">
      <h3 className="mb-1 border-b border-line pb-0.5 text-[1.080em] font-semibold break-after-avoid">{props.title}</h3>
      {props.children}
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

function Point(props: { risk: Risk; lines: Result[][]; known: Set<string> }) {
  const { t, date } = useWords()
  const { everything } = usePerson()
  const { title } = useRiskWords()
  const why = useWhy()
  const { risk, lines } = props
  const finding = everything.findings.find((one) => one.id === risk.finding)
  return (
    <li className="grid gap-x-6 border-b border-line py-1.5 break-inside-avoid last:border-0 sm:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
      <div className="min-w-0 break-words">
        <strong className="font-semibold">{title(risk)}</strong>
        <p className="text-quiet">
          {why(risk, lines.some((line) => line.at(-1)!.average !== null))}
          {risk.discussed && `; ${t.doctor.discussed(date(risk.discussed.date))}`}
        </p>
      </div>
      <div className="min-w-0 break-words">
        {finding && <p><q>{finding.quote || finding.title}</q> {finding.ai && `(${t.review.ai.sign}) `}<span className="text-quiet">({date(finding.date)})</span></p>}
        {lines.flatMap((line) => byUnit(line).map((part, index) => (
          <Values key={`${rowKey(line[0]!)} ${index}`} line={part} short={props.known.has(rowKey(line[0]!))} />
        )))}
      </div>
    </li>
  )
}

/** The newest value with its range, and the ones before it. */
function Values(props: { line: Result[]; short: boolean }) {
  const { t, date, month } = useWords()
  const values = useValues()
  const { line } = props
  const one = line.at(-1)!
  const source = one.range && one.range.source !== 'printed' ? `, ${t.doctor.ranges[one.range.source]}` : ''
  const before = line.slice(0, -1).filter((other) => other.date !== one.date).slice(-BEFORE).reverse()
  return (
    <div className="[&+&]:mt-1">
      <p>
        {values.name(one)} <strong className="font-semibold">{values.withUnit(one)}</strong> {statusSign(one.status)}{' '}
        <span className="text-quiet">({props.short ? t.doctor.above : `${values.range(one.range)}${source}; ${values.when(one)}`})</span>
      </p>
      {one.clarified && !props.short && (
        <p>{t.doctor.clarifiedOn(date(one.clarified.date))} {one.clarified.note}</p>
      )}
      {before.length > 0 && !props.short && (
        <p className="text-quiet">
          {t.doctor.before(before.map((other) => {
            const same = other.same?.unit === one.unit ? values.plain(Number(other.same!.value.toPrecision(4))) : null
            const shown = same ?? (other.unit === one.unit ? values.value(other) : values.withUnit(other))
            // `withUnit` has the mark already.
            const mark = other.ai && (same !== null || other.unit === one.unit) ? ` (${t.review.ai.sign})` : ''
            return `${shown}${mark} (${month(other.date)})`
          }).join(', '))}
        </p>
      )}
    </div>
  )
}

function FindingLine(props: { finding: Finding }) {
  const { t, date } = useWords()
  const { finding } = props
  return (
    <li className="break-inside-avoid break-words">
      {finding.title} {finding.ai && `(${t.review.ai.sign}) `}<span className="text-quiet">({date(finding.date)})</span>
    </li>
  )
}

function GlucosePart(props: { base: string }) {
  const { t, date, number } = useWords()
  const { knowledge } = usePerson()
  const { data } = useLoad<GlucoseSummary>(`${props.base}/glucose`)
  if (!data?.averages.length) return null
  return (
    <Part title={t.doctor.glucose}>
      <p>{t.doctor.glucosePeriod}</p>
      <ul>
        {data.averages.map((one) => (
          <li key={one.id}>
            {knowledge.marker(one.marker_id)}:{' '}
            <strong className="font-semibold">{number(one.value)} {one.unit}</strong>{' '}
            <span className="text-quiet">
              ({date(one.first)} – {date(one.date)}; {t.glucose.readings(one.readings, one.days)})
            </span>
          </li>
        ))}
      </ul>
    </Part>
  )
}

function PressurePart(props: { base: string }) {
  const { t } = useWords()
  const { data } = useLoad<PressureSummary>(`${props.base}/readings`)
  if (!data?.periods.length) return null
  const d = t.doctor
  const { systolic, diastolic } = data.limits
  const limit = systolic?.high && diastolic?.high ? `${systolic.high}/${diastolic.high}` : ''
  const month = data.periods.find((one) => one.name === 'month')
  const periods = data.periods.filter((one) => one.name !== 'week')
  return (
    <Part title={d.pressure}>
      <ul>
        {periods.map((one) => (
          <li key={one.name}>
            {d.periods[one.name as keyof typeof d.periods]}: <strong className="font-semibold">{pair(one.average)} mmHg</strong>
            {one.average.pulse !== null && `, ${d.pulse(one.average.pulse)}`}{' '}
            <span className="text-quiet">
              ({d.pressureLine(one.readings, one.days, one.high, limit)}
              {one === month && one.morning && one.evening && `; ${d.dayTimes(pair(one.morning), pair(one.evening))}`})
            </span>
          </li>
        ))}
      </ul>
      {data.irregular > 0 && <p>{d.irregular(data.irregular)}</p>}
    </Part>
  )
}

type Item = { key: string; one: Result }

function Compact(props: { items: Item[]; newest: string; area?: string }) {
  const { month } = useWords()
  const values = useValues()
  return (
    <p className="break-inside-avoid">
      {props.area && <span className="font-medium">{props.area}: </span>}
      {props.items.map(({ key, one }, index) => (
        <span key={key}>
          {index > 0 && ' · '}
          {values.name(one)} {values.withUnit(one)}
          {one.date !== props.newest && <span className="text-quiet"> ({month(one.date)})</span>}
        </span>
      ))}
    </p>
  )
}

function useAreas(items: Item[]): [name: string, items: Item[]][] {
  const { t } = useWords()
  const { knowledge } = usePerson()
  return [...knowledge.catalog.areas.map((one) => one.id)]
    .map((id): [string, Item[]] => [t.areas[id as AreaId] ?? knowledge.area(id), items.filter(({ one }) => one.area === id)])
    .filter(([, mine]) => mine.length > 0)
}

function ByArea(props: { items: Item[]; newest: string }) {
  return (
    <div className="grid gap-0.5">
      {useAreas(props.items).map(([name, mine]) => <Compact key={name} area={name} items={mine} newest={props.newest} />)}
    </div>
  )
}

function Table(props: { items: Item[] }) {
  const { t, day } = useWords()
  const values = useValues()
  const areas = useAreas(props.items)
  return (
    <section className="mt-5 break-before-page">
      <h3 className="mb-1 text-[1.080em] font-semibold">{t.doctor.table}</h3>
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
