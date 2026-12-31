import { useEffect, useState } from 'react'
import { get, isActive, post, put, type Task } from '../api'
import { useLoad, useTasks } from '../data'
import { reason, useWords } from '../i18n'
import {
  Button, Field, Message, Notice, onSubmit, Section, SelectField, TextField, useAction,
} from '../ui'
import { StateIcon } from '../values'
import { SettingsTitle } from './settings-title'

type Program = 'basalt' | 'llama_cpp' | 'ollama' | 'lm_studio' | 'vllm' | 'other'
/** As much as the assistant needs to know most results and still has room to think. */
const ENOUGH_CONTEXT = 32768
/** The usual ports, from the documentation of each program. */
const PORTS: Record<Program, string> = {
  basalt: '8080', llama_cpp: '9931', ollama: '11434', lm_studio: '1234', vllm: '8000', other: '8080',
}
const PROGRAMS = Object.keys(PORTS) as Program[]

type Step = {
  step: 'reach' | 'sign_in' | 'model' | 'answer' | 'image' | 'structure' | 'page' | 'level'
  state: 'running' | 'ok' | 'failed'
  error?: string
  note?: string
  seconds?: number
  right?: number
  total?: number
}
type Score = {
  model: string
  values: number
  units: number
  ranges: number
  total: number
  invented: number
  error: string | null
  seconds: number
}
type Level = 'max' | 'xhigh' | 'high' | 'medium' | 'low' | 'minimal' | 'on' | 'none'
/** For servers that do not say which levels a model has. */
const USUAL_LEVELS: Level[] = ['xhigh', 'high', 'medium', 'low', 'none']
type Offered = {
  id: string
  /** Highest first. Null: the server does not say it. */
  efforts: Level[] | null
  default_effort: Level | ''
}
type Settings = {
  program: Program
  url: string
  has_key: boolean
  model: string
  text_model: string
  context: number
  /** What the program itself said in the last test. 0: nothing. */
  context_found: number
  /** How much the model thinks before a text. Empty: the program decides. */
  effort: Level | ''
  silence_minutes: number
  read_twice: boolean
  tested: boolean
  cloud: boolean
  test: (Task & { outcome: { steps?: Step[] } | null }) | null
  comparison: (Task & { outcome: { models?: Score[] } | null }) | null
}

export function ModelPage() {
  const { t } = useWords()
  const { data, reload, error } = useLoad<Settings>('/admin/model')
  const { problem } = useWords()
  const [unsaved, setUnsaved] = useState(false)
  const running = [data?.test, data?.comparison].some((one) => one && isActive(one))
  useEffect(() => {
    if (!running) return
    const timer = setInterval(() => void reload(), 1500)
    return () => clearInterval(timer)
  }, [running, reload])
  return (
    <>
      <SettingsTitle title={t.settings.model} intro={t.model.intro} />
      {error ? <Message text={problem(error)} /> : null}
      {data && <ModelForm now={data} onSaved={reload} onUnsaved={setUnsaved} />}
      {data?.url && data.model && (
        <>
          {unsaved && <Notice className="mt-7">{t.model.unsaved}</Notice>}
          <Test now={data} onChange={reload} />
          <Compare now={data} onChange={reload} />
        </>
      )}
    </>
  )
}

function ModelForm(props: {
  now: Settings
  onSaved: () => Promise<void>
  onUnsaved: (unsaved: boolean) => void
}) {
  const { t, number } = useWords()
  const { now, onUnsaved } = props
  const { refresh } = useTasks()
  const [program, setProgram] = useState(now.program)
  const [url, setUrl] = useState(now.url)
  const [key, setKey] = useState('')
  const [dropKey, setDropKey] = useState(false)
  const [model, setModel] = useState(now.model)
  const [textModel, setTextModel] = useState(now.text_model)
  const [context, setContext] = useState(now.context ? String(now.context) : '')
  const [silence, setSilence] = useState(String(now.silence_minutes))
  const [twice, setTwice] = useState(now.read_twice)
  const [cloud, setCloud] = useState(now.cloud)
  const [askCloud, setAskCloud] = useState(now.cloud)
  const [effort, setEffort] = useState(now.effort)
  const [offered, setOffered] = useState<Offered[] | null>(null)
  /** Like `offered`, but asked for without a click, only for the levels. */
  const [listed, setListed] = useState<Offered[] | null>(null)
  const [saved, setSaved] = useState(false)
  const { busy, error, setError, run } = useAction()
  const local = /^(https?:\/\/)?(localhost|127\.)/.test(url.trim())

  const minutes = Number(silence) || 10
  const unsaved = program !== now.program || url.trim() !== now.url || model.trim() !== now.model ||
    textModel.trim() !== now.text_model || Number(context) !== now.context || effort !== now.effort || minutes !== now.silence_minutes || twice !== now.read_twice ||
    key !== '' || dropKey
  useEffect(() => onUnsaved(unsaved), [onUnsaved, unsaved])

  useEffect(() => {
    setListed(null)
    if (!now.url) return
    let current = true
    // Without an answer, the usual levels are offered.
    get<Offered[]>('/admin/model/list').then((found) => { if (current) setListed(found) }, () => { if (current) setListed([]) })
    return () => { current = false }
  }, [now.url])

  /** The confirmation and the list of models only count for the address they were given for. */
  const type = (address: string) => {
    const same = address.trim() === now.url
    setUrl(address)
    setCloud(same && now.cloud)
    setAskCloud(same && now.cloud)
    setOffered(null)
  }
  const save = async () => {
    try {
      await put('/admin/model', {
        program, url, model, text_model: textModel, context: Number(context), effort, silence_minutes: minutes,
        read_twice: twice, cloud_confirmed: cloud, key: dropKey ? '' : key || null,
      })
    } catch (caught) {
      if ((caught as { code?: string }).code === 'cloud_unconfirmed') setAskCloud(true)
      throw caught
    }
    // The server completes an address, and never sends the key back.
    setUrl((await get<Settings>('/admin/model')).url)
    setKey('')
    setDropKey(false)
    await Promise.all([props.onSaved(), refresh()])
  }
  const send = async () => {
    setSaved(false)
    setSaved(await run(save))
  }
  /** The list belongs to the saved address, so save it first. */
  const list = () =>
    run(async () => {
      await save()
      const found = await get<Offered[]>('/admin/model/list')
      setOffered(found)
      if (!model && found[0]) setModel(found[0].id)
    })
  return (
    <form onSubmit={onSubmit(send)} className="grid gap-4" onChange={() => { setSaved(false); setError(null) }}>
      <div className="grid gap-4 sm:grid-cols-2">
        <SelectField label={t.model.program} value={program} onPick={setProgram} options={PROGRAMS.map((one) => [one, t.model.programs[one]] as const)} />
        <TextField label={t.model.address} help={t.model.addressHelp(PORTS[program])} placeholder={`http://192.168.1.20:${PORTS[program]}`} autoComplete="off" spellCheck={false} inputMode="url" value={url} onChange={(event) => type(event.target.value)} />
      </div>
      <Notice>
        <p>{t.model.hints[program]}</p>
        {local && <p className="mt-1.5 font-medium">{t.model.localhost}</p>}
      </Notice>
      <Field label={t.model.key} help={now.has_key ? t.model.keySaved : t.model.keyHelp}>
        {(link) => <input {...link} type="password" autoComplete="new-password" className="field" value={key} disabled={dropKey} placeholder={now.has_key ? '••••••••' : ''} onChange={(event) => setKey(event.target.value)} />}
      </Field>
      {now.has_key && <Check label={t.model.dropKey} checked={dropKey} onChange={setDropKey} />}
      <div className="grid items-start gap-4 sm:grid-cols-2">
        <TextField label={t.model.model} help={t.model.modelHelp} list="models" autoComplete="off" spellCheck={false} maxLength={200} value={model} onChange={(event) => setModel(event.target.value)} />
        <TextField label={t.model.textModel} help={t.model.textModelHelp} list="models" autoComplete="off" spellCheck={false} maxLength={200} value={textModel} onChange={(event) => setTextModel(event.target.value)} />
      </div>
      <datalist id="models">{offered?.map((one) => <option key={one.id} value={one.id} />)}</datalist>
      <div>
        <Button onClick={list} disabled={busy || !url.trim()}>{t.model.list}</Button>
        {offered && (
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <span className="text-[13px] text-quiet">{t.model.offered(offered.length)}</span>
            {offered.slice(0, 30).map(({ id: one }) => (
              <button key={one} type="button" aria-pressed={one === model} onClick={() => setModel(one)} className={`min-h-11 rounded-full border px-3.5 break-all ${one === model ? 'border-text bg-surface font-semibold' : 'border-line'}`}>{one}</button>
            ))}
          </div>
        )}
      </div>
      <LevelField
        effort={effort} onPick={setEffort}
        offered={url.trim() === now.url ? offered ?? listed : []} model={textModel.trim() || model.trim()}
      />
      <TextField className="sm:max-w-[480px]" label={t.model.context} help={t.model.contextHelp} placeholder={t.model.contextUnknown} type="number" min={2048} max={10000000} value={context} onChange={(event) => setContext(event.target.value)} />
      {!context && now.context_found > 0 && <p className="-mt-2 text-[13px] text-quiet">{t.model.contextFound(number(now.context_found))}</p>}
      {(Number(context) || now.context_found) < ENOUGH_CONTEXT && <Notice className="sm:max-w-[640px]">{t.model.contextSmall}</Notice>}
      <TextField className="sm:max-w-[300px]" label={t.model.silence} help={t.model.silenceHelp} type="number" min={1} max={120} value={silence} onChange={(event) => setSilence(event.target.value)} />
      <Check label={t.model.twice} help={t.model.twiceHelp} checked={twice} onChange={setTwice} />
      {askCloud && (
        <Notice className="border border-bad">
          <p className="font-semibold">{t.model.cloudTitle}</p>
          <p className="mt-1">{t.model.cloudText}</p>
          {/^http:\/\//i.test(url.trim()) && <p className="mt-1 font-semibold">{t.model.cloudPlain}</p>}
          <Check label={t.model.cloudConfirm} checked={cloud} onChange={setCloud} />
        </Notice>
      )}
      <Message text={error} />
      <Message good text={saved ? t.common.saved : null} />
      <div><Button type="submit" look="primary" disabled={busy}>{t.common.save}</Button></div>
    </form>
  )
}

/** Exactly the levels of the model that writes, if the server says them. */
function LevelField(props: {
  effort: Level | ''
  onPick: (effort: Level | '') => void
  /** Null: not known yet. */
  offered: Offered[] | null
  model: string
}) {
  const { t } = useWords()
  const { effort, offered } = props
  const found = offered?.find((one) => one.id === props.model)
  const said = found?.efforts
  const levels = said ? (said.length > 1 ? said : []) : USUAL_LEVELS
  const options: [Level | '', string][] = [
    ['', t.model.levelDefault(found?.default_effort ? t.model.levels[found.default_effort] : '')],
    ...levels.map((one): [Level, string] => [one, t.model.levels[one]]),
  ]
  // A saved level never disappears by itself, for example after another model was chosen.
  if (effort && !levels.includes(effort)) options.push([effort, t.model.levelMissing(t.model.levels[effort])])
  return (
    <div className="grid gap-2">
      <SelectField className="sm:max-w-[480px]" label={t.model.level} help={t.model.levelHelp} value={effort} onPick={props.onPick} options={options} />
      {offered && props.model && !said && <p className="text-[13px] text-quiet">{t.model.levelsUnknown}</p>}
      {said && !levels.length && <p className="text-[13px] text-quiet">{t.model.levelsNone}</p>}
    </div>
  )
}

export function Check(props: { label: string; help?: string; checked: boolean; onChange: (on: boolean) => void }) {
  return (
    <label className="flex min-h-11 items-start gap-3 py-2">
      <input type="checkbox" className="mt-0.5 size-5 shrink-0 accent-(--ac)" checked={props.checked} onChange={(event) => props.onChange(event.target.checked)} />
      <span>
        {props.label}
        {props.help && <span className="block text-[13px] text-quiet">{props.help}</span>}
      </span>
    </label>
  )
}

function Test(props: { now: Settings; onChange: () => Promise<void> }) {
  const { t, number } = useWords()
  const { test } = props.now
  const { busy, error, run } = useAction()
  const active = test !== null && isActive(test)
  const steps = test?.outcome?.steps ?? []
  return (
    <Section title={t.model.test}>
      <p className="mb-3 max-w-[64ch] text-quiet">{t.model.testText}</p>
      <div className="flex flex-wrap gap-2.5">
        <Button disabled={busy || active} onClick={() => run(async () => { await post('/admin/model/test'); await props.onChange() })}>{t.model.testStart}</Button>
        {active && <Button look="link" onClick={() => run(async () => { await post(`/tasks/${test.id}/stop`); await props.onChange() })}>{t.tasks.stop}</Button>}
      </div>
      <Message text={error} />
      <div role="status">
        {active && !steps.length && <p className="mt-2">{t.model.testStarts}</p>}
        {test?.state === 'failed' && !steps.length && <p className="mt-2 text-bad">{reason(t, test.error ?? '')}</p>}
        <ul className="mt-2">
          {steps.map((one) => (
            <li key={one.step} className="flex items-start gap-3 border-b border-line py-2.5">
              <StateIcon state={one.state === 'ok' ? 'fine' : one.state === 'failed' ? 'notable' : 'outdated'} />
              <span className="min-w-0 flex-1">
                {t.model.steps[one.step]}
                <span className="sr-only">: {t.model.stepStates[one.state]}</span>
                {one.error && <span className="block">{reason(t, one.error)}</span>}
                {one.note === 'not_listed' && <span className="block text-[13px] text-quiet">{t.model.notListed}</span>}
                {one.step === 'structure' && one.note && one.note !== 'schema' && <span className="block text-[13px] text-quiet">{t.model.withoutSchema}</span>}
                {one.total !== undefined && <span className="block text-[13px] text-quiet">{t.model.score(one.right ?? 0, one.total)}</span>}
              </span>
              {one.seconds !== undefined && <span className="text-[13px] text-quiet">{number(one.seconds)} s</span>}
            </li>
          ))}
        </ul>
        {!active && props.now.tested && <p className="mt-2.5 font-medium">{t.model.works}</p>}
      </div>
    </Section>
  )
}

function Compare(props: { now: Settings; onChange: () => Promise<void> }) {
  const { t, number } = useWords()
  const { comparison, model } = props.now
  const [names, setNames] = useState(model)
  const { busy, error, run } = useAction()
  const active = comparison !== null && isActive(comparison)
  const found = comparison?.outcome?.models ?? []
  const wanted = names.split(/\n/).map((one) => one.trim()).filter(Boolean)
  return (
    <Section title={t.model.compare}>
      <p className="mb-3 max-w-[64ch] text-quiet">{t.model.compareText}</p>
      <Field label={t.model.compareNames} help={t.model.compareHelp}>
        {(link) => <textarea {...link} rows={3} spellCheck={false} className="field py-2" value={names} onChange={(event) => setNames(event.target.value)} />}
      </Field>
      <div className="mt-3 flex flex-wrap gap-2.5">
        <Button disabled={busy || active || !wanted.length || wanted.length > 10} onClick={() => run(async () => { await post('/admin/model/compare', { models: wanted }); await props.onChange() })}>{t.model.compareStart}</Button>
        {active && <Button look="link" onClick={() => run(async () => { await post(`/tasks/${comparison.id}/stop`); await props.onChange() })}>{t.tasks.stop}</Button>}
      </div>
      <Message text={error} />
      <p role="status" className="mt-2">
        {active && t.model.comparing(comparison.done, comparison.total ?? 0)}
        {comparison?.state === 'failed' && reason(t, comparison.error ?? '')}
      </p>
      {found.length > 0 && (
        <div tabIndex={0} role="region" aria-label={t.model.compare} className="overflow-x-auto">
          <table className="w-full text-left">
            <thead className="text-[13px] text-quiet">
              <tr className="border-b border-edge">
                {[t.model.model, t.model.values, t.model.units, t.model.ranges, t.model.invented, t.model.time].map((one) => <th key={one} scope="col" className="py-1.5 pr-4 font-medium">{one}</th>)}
              </tr>
            </thead>
            <tbody>
              {found.map((one) => (
                <tr key={one.model} className="border-b border-line">
                  <th scope="row" className="py-2.5 pr-4 font-medium break-all">{one.model}</th>
                  {one.error ? <td colSpan={4} className="py-2.5 pr-4">{reason(t, one.error)}</td> : (
                    <>
                      {[one.values, one.units, one.ranges].map((right, index) => <td key={index} className="py-2.5 pr-4 whitespace-nowrap tabular-nums">{right} / {one.total}</td>)}
                      <td className="py-2.5 pr-4 tabular-nums">{one.invented}</td>
                    </>
                  )}
                  <td className="py-2.5 whitespace-nowrap tabular-nums">{number(Math.round(one.seconds))} s</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Section>
  )
}
