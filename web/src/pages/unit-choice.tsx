/** The unit in which this account sees a marker, and the blood sugar that belongs to an HbA1c. */
import { put, type GlucoseSummary, type Result } from '../api'
import { usePerson } from '../data'
import { useWords } from '../i18n'
import { useSignedIn } from '../session'
import { LinkButton, Message, Section, SelectField, useAction } from '../ui'
import { isHomeGlucose, markerPage, StateIcon, useValues } from '../values'

/** Nothing if there is no other unit into which the values can be converted. */
export function UnitChoice(props: { marker: string }) {
  const { t } = useWords()
  const { me, reload } = useSignedIn()
  const { knowledge } = usePerson()
  const { busy, error, run } = useAction()
  const marker = knowledge.markers.get(props.marker)
  if (!marker?.choices.length) return null
  const sugar = props.marker === 'glucose' || props.marker === 'glucose_fasting' || isHomeGlucose(props.marker)
  return (
    <div className={`max-w-full ${marker.family.length > 1 ? 'w-[300px]' : 'w-[210px]'}`}>
      <SelectField
        label={sugar ? t.units.glucose : marker.family.length > 1 ? t.units.lipids : t.units.label}
        value={me.units[marker.id] ?? ''}
        disabled={busy}
        // The person is loaded again as soon as the account has the new unit.
        onPick={(unit) => void run(async () => { await put('/me/units', { marker_id: marker.id, unit: unit || null }); await reload() })}
        options={[['', props.marker === 'weight' || isHomeGlucose(props.marker) ? t.units.measured : t.units.printed], ...marker.choices.map((one) => [one, one] as const)]}
      />
      <Message text={error} />
    </div>
  )
}

/** The average blood sugar that belongs to an HbA1c, and whether the readings from home fit it.
 *  A hint about the measurements, not a risk. */
export function Hba1cAndGlucose(props: { result: Result; found: GlucoseSummary['hba1c']; from: 'hba1c' | 'glucose' }) {
  const { t, date, number } = useWords()
  const { to } = usePerson()
  const values = useValues()
  const { result, found } = props
  const words = t.glucose.hba1c
  const show = (value: number) => number(Number(value.toPrecision(3)))
  const { estimate } = result
  const state = found?.state
  if (!estimate && !found) return null
  const compared = found && found.average !== null && (state === 'fits' || state === 'lower' || state === 'higher') ? state : null
  return (
    <Section title={found ? words.title : words.titleEstimate}>
      {compared && (
        <p className="flex items-center gap-2 font-medium">
          <StateIcon state={compared === 'fits' ? 'fine' : 'watch'} />{words.states[compared]}
        </p>
      )}
      {estimate && (
        <dl className="mt-2 grid max-w-[560px] grid-cols-[1fr_auto] gap-x-5 tabular-nums [&>*]:border-b [&>*]:border-line [&>*]:py-2">
          {compared && (
            <>
              <dt>{words.home}<span className="block text-[13px] text-quiet">{date(found!.from)} – {date(found!.to)} · {t.glucose.readings(found!.readings, found!.days)}</span></dt>
              <dd className="text-right"><strong className="font-semibold">{show(found!.average!)}</strong> {found!.unit}</dd>
            </>
          )}
          <dt>{words.expected(values.withUnit(result))}<span className="block text-[13px] text-quiet">{words.usual}</span></dt>
          <dd className="text-right">≈ <strong className="font-semibold">{show(estimate.average)}</strong> {estimate.unit}<span className="block text-[13px] text-quiet">{show(estimate.low)} – {show(estimate.high)}</span></dd>
        </dl>
      )}
      {compared ? <p className="mt-2 max-w-[72ch]">{words.meaning[compared]} {compared !== 'fits' && words.reasons}</p>
        : found && (
          <p className="mt-2 max-w-[72ch] text-quiet">
            {state === 'few' ? words.few(date(result.date), found.days) : state === 'one_sided' ? words.oneSided : words.noTable(values.withUnit(result))}
          </p>
        )}
      <p className="mt-2 max-w-[72ch] text-[13px] text-quiet">{words.source}</p>
      {props.from === 'glucose' ? <LinkButton to={to(markerPage('hba1c'))}>{words.open}</LinkButton>
        : (
          <div className="mt-3 flex flex-wrap items-end gap-x-5 gap-y-2">
            <UnitChoice marker="glucose" />
            {found && <LinkButton to={to('trends/glucose')}>{t.glucose.open}</LinkButton>}
          </div>
        )}
    </Section>
  )
}
