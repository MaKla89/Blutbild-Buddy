import { useCallback, useEffect, useState } from 'react'
import { get } from '../api'
import { useWords } from '../i18n'
import { useSignedIn } from '../session'
import { Message, Section, useAction } from '../ui'
import { SettingsTitle } from './settings-title'

type Part = { name: string; version: string; licence: string; text: string }

export function AboutPage() {
  const { t } = useWords()
  const { me } = useSignedIn()
  const [parts, setParts] = useState<Part[]>([])
  const { error, run } = useAction()
  const load = useCallback(async () => setParts(await get<Part[]>('/licences')), [])
  useEffect(() => {
    void run(load)
    // Only once, when the page opens.
  }, [load])
  return (
    <>
      <SettingsTitle title={t.settings.about} intro={t.about.version(me.version)} />
      <Section title={t.about.medical}>
        <p className="max-w-[64ch]">{t.about.medicalText}</p>
      </Section>
      <Section title={t.about.design}>
        <p className="max-w-[64ch]">
          {t.about.designText[0]}
          <a
            href="https://github.com/jesdga95/basalt"
            target="_blank"
            rel="noreferrer"
            className="font-medium text-accent underline underline-offset-3"
          >
            Basalt
          </a>
          {t.about.designText[1]}
        </p>
      </Section>
      <Section title={t.about.licences}>
        <p className="mb-2 max-w-[64ch]">{t.about.licencesText}</p>
        <Message text={error} />
        {parts.length > 0 && (
          <details>
            <summary className="min-h-11 cursor-pointer content-center font-medium text-accent">{t.about.parts(parts.length)}</summary>
            <ul>
              {parts.map((part) => (
                <li key={`${part.name} ${part.version}`} className="border-b border-line">
                  <details>
                    <summary className="flex min-h-11 cursor-pointer flex-wrap items-center justify-between gap-x-4 py-1.5">
                      <span>
                        {part.name} <span className="text-quiet">{part.version}</span>
                      </span>
                      <span className="text-[13px] text-quiet">{part.licence}</span>
                    </summary>
                    <pre className="max-h-80 overflow-auto pb-4 text-[13px] whitespace-pre-wrap text-quiet" tabIndex={0}>
                      {part.text || t.about.noText}
                    </pre>
                  </details>
                </li>
              ))}
            </ul>
          </details>
        )}
      </Section>
    </>
  )
}
