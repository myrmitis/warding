import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ArrowRight, Check, Download, LockKeyhole, LoaderCircle } from 'lucide-react'
import { Btn, Checkbox } from '../components/ui'
import type { ProjectRun } from '../types'
import './Delivery.css'

type Props = {
  busy: boolean
  workspace: string
  error: string
  submit: (brief: string, execute: boolean) => void
}

function stages(t: ReturnType<typeof useTranslation>['t'], fix: boolean, observe: boolean) {
  const labels = [fix ? t('delivery.reproduce') : t('delivery.scope'), t('delivery.build'),
    t('delivery.verify'), t('delivery.review'), t('delivery.handoff')]
  if (observe) labels.push(t('delivery.monitor'))
  return labels
}

export function DeliveryComposer({ busy, workspace, error, submit }: Props) {
  const { t } = useTranslation()
  const [goal, setGoal] = useState('')
  const [acceptance, setAcceptance] = useState('')
  const [checks, setChecks] = useState('')
  const [fix, setFix] = useState(false)
  const [observe, setObserve] = useState(false)
  const brief = JSON.stringify({ goal: goal.trim(), acceptance: acceptance.trim(), checks: checks.trim(), fix, observe })
  const disabled = busy || !goal.trim() || !acceptance.trim() || !workspace.trim()
  return (
    <section className="delivery" aria-label={t('delivery.title')}>
      <div className="delivery-heading">
        <h2>{t('delivery.start')}</h2>
        <div className="delivery-kind">
          <Btn type="button" aria-pressed={!fix} disabled={busy} onClick={() => setFix(false)}>{t('delivery.feature')}</Btn>
          <Btn type="button" aria-pressed={fix} disabled={busy} onClick={() => setFix(true)}>{t('delivery.fix')}</Btn>
        </div>
      </div>
      <ol className="delivery-track" aria-label={t('delivery.status')}>
        {stages(t, fix, observe).map((label, index) => (
          <li key={label}>
            {index === 5 && <LockKeyhole className="lucide-inline" aria-hidden />}
            {label}
          </li>
        ))}
      </ol>
      <div className="delivery-brief">
        <label>{t('delivery.goal')}
          <textarea value={goal} onChange={e => setGoal(e.target.value)} disabled={busy} maxLength={800} rows={4} />
        </label>
        <label>{t('delivery.acceptance')}
          <textarea value={acceptance} onChange={e => setAcceptance(e.target.value)} disabled={busy} maxLength={800} rows={4} />
        </label>
      </div>
      <label>{t('delivery.checks')}
        <input type="text" value={checks} onChange={e => setChecks(e.target.value)} maxLength={220} disabled={busy} />
      </label>
      <label className="delivery-observe">
        <Checkbox checked={observe} onChange={e => setObserve(e.target.checked)} disabled={busy} />
        {t('delivery.observe')}
      </label>
      {error && <p role="alert" className="text-danger break-words">{error}</p>}
      <footer>
        <p role="status">{workspace.trim() ? t('delivery.hint') : t('delivery.workspace')}</p>
        <div className="delivery-actions">
          <Btn type="button" disabled={disabled} onClick={() => submit(brief, false)}>{t('delivery.plan')}</Btn>
          <Btn type="button" disabled={disabled} onClick={() => submit(brief, true)}>
            {t('delivery.run')}{busy ? <LoaderCircle className="lucide-inline motion-safe:animate-spin" aria-hidden /> : <ArrowRight className="lucide-inline" aria-hidden />}
          </Btn>
        </div>
      </footer>
    </section>
  )
}

function download(run: ProjectRun, note: string) {
  const text = [
    run.name || run.task_id, run.status, run.branch_name, run.work_dir,
    note, run.original_input,
    ...run.task_details.map(step => [
      '[' + step.status + '] ' + step.title, step.description, step.harness, step.result, step.error,
    ].filter(Boolean).join('\n')),
    run.error,
  ].filter(Boolean).join('\n\n')
  const url = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = 'warding-' + run.task_id + '.txt'
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function DeliveryReport({ run }: { run: ProjectRun }) {
  const { t } = useTranslation()
  const passed = run.task_details.filter(step => step.status === 'passed').length
  return (
    <section aria-label={t('delivery.status')} className="delivery-report">
      <div className="delivery-heading">
        <div className="min-w-0">
          <div className="flex flex-wrap gap-2 items-center">
            <strong>{t('delivery.title')}</strong>
            <span className="delivery-progress" aria-hidden>
              {run.task_details.map(step => <i key={step.index} data-status={step.status} />)}
            </span>
            <span>{passed} / {run.task_details.length}</span>
          </div>
          <p className="break-all">{[run.branch_name, run.work_dir].filter(Boolean).join(' · ')}</p>
        </div>
        <Btn type="button" onClick={() => download(run, t('delivery.agentReport'))}>
          <Download className="lucide-inline" aria-hidden />{t('delivery.evidence')}
        </Btn>
      </div>
      <details>
        <summary>{t('delivery.ready')}</summary>
        <p>{t('delivery.agentReport')}</p>
        {run.task_details.map(step => (
          <article key={step.index}>
            <h3>{step.status === 'passed' && <Check className="lucide-inline text-ok" aria-hidden />} {step.title}</h3>
            <p className="whitespace-pre-wrap break-words">{step.error || step.result || step.description || t('delivery.waiting')}</p>
          </article>
        ))}
      </details>
    </section>
  )
}
