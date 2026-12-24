import { useQuery } from '@tanstack/react-query'
import { api } from '../api/client'
import { fmtNumber } from '../i18n/format'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ArrowRight, Check, Download, GitCompareArrows, LockKeyhole, LoaderCircle } from 'lucide-react'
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
  const formId = useId()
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
        <label htmlFor={formId + '-goal'}>{t('delivery.goal')}
          <textarea id={formId + '-goal'} aria-label={t('delivery.goal')} value={goal} onChange={e => setGoal(e.target.value)} disabled={busy} maxLength={800} rows={4} />
        </label>
        <label htmlFor={formId + '-acceptance'}>{t('delivery.acceptance')}
          <textarea id={formId + '-acceptance'} aria-label={t('delivery.acceptance')} value={acceptance} onChange={e => setAcceptance(e.target.value)} disabled={busy} maxLength={800} rows={4} />
        </label>
      </div>
      <label htmlFor={formId + '-checks'}>{t('delivery.checks')}
        <input id={formId + '-checks'} aria-label={t('delivery.checks')} type="text" value={checks} onChange={e => setChecks(e.target.value)} maxLength={220} disabled={busy} />
      </label>
      <label htmlFor={formId + '-observe'} className="delivery-observe">
        <Checkbox id={formId + '-observe'} checked={observe} onChange={e => setObserve(e.target.checked)} disabled={busy} />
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
      '[' + step.status + '] ' + step.title,
      step.checkpoint_head && [step.checkpoint_base, step.checkpoint_head].join(' → '),
      step.description, step.harness, step.result, step.error,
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

function Checkpoints({ run }: { run: ProjectRun }) {
  const { t } = useTranslation()
  const [selected, setSelected] = useState('')
  const [copied, setCopied] = useState('')
  const stages = run.task_details.filter(s => s.checkpoint_base && s.checkpoint_head)
  const latest = stages.at(-1)?.checkpoint_head
  const verified = stages.find(s => s.kind === 'test' && s.status === 'passed')
  const changed = verified && verified.checkpoint_head !== latest
  const attention = run.task_details.find(s => s.status === 'failed') ??
    (run.status === 'paused' ? run.task_details.find(s => s.status === 'pending') : undefined)
  const delta = useQuery({
    queryKey: ['delivery', run.task_id, latest, selected],
    queryFn: () => api.deliveryChanges(run.task_id, selected),
    enabled: !!selected && !!latest,
    retry: false,
    refetchInterval: selected ? 15_000 : false,
    refetchOnWindowFocus: 'always',
  })
  const diff = delta.data
  const command = diff && [diff.base, diff.head].every(ref => /^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(ref))
    ? 'git diff --no-ext-diff --no-textconv ' + diff.base + ' ' + diff.head + ' --' : ''
  const [fallback, setFallback] = useState('')
  async function copy() {
    try {
      await navigator.clipboard.writeText(command)
      setCopied(command)
      setFallback('')
    } catch {
      setFallback(command)
    }
  }
  return <>
    {attention && <p className="delivery-caution"><strong>{t('delivery.next')}</strong> · {attention.title}</p>}
    {changed && <p className="delivery-caution" role="status">{t('delivery.drift')}</p>}
    {latest && <div className="delivery-compare">
      <Btn type="button" className="delivery-disclosure" aria-expanded={!!selected}
        onClick={() => setSelected(selected ? '' : changed ? 'since' : 'all')}>
        <GitCompareArrows className="lucide-inline" aria-hidden />
        {t('delivery.compare')} <code>{latest.slice(0, 8)}</code>
      </Btn>
      {selected && <>
        <div className="delivery-revisions">
          <div className="delivery-ranges" role="group" aria-label={t('delivery.history')}>
            {[
              { value: 'all', label: t('delivery.all') },
              ...(verified ? [{ value: 'since', label: t('delivery.since') }] : []),
              ...stages.map(s => ({ value: String(s.index), label: fmtNumber(s.index) + '. ' + s.title })),
            ].map(item => <Btn type="button" key={item.value} aria-pressed={selected === item.value}
              aria-label={item.label} title={item.label} onClick={() => setSelected(item.value)}>
                {/^\d+$/.test(item.value) ? fmtNumber(Number(item.value)) : item.label}
              </Btn>)}
          </div>
          {diff && !delta.isError && <>
            <code dir="ltr">{diff.base.slice(0, 8)} → {diff.head.slice(0, 8)}</code>
            {command && <Btn type="button" className="delivery-disclosure" onClick={copy}>
              {copied === command ? t('delivery.copied') : t('delivery.copy')}
            </Btn>}
          </>}
        </div>
        {delta.isPending ? <LoaderCircle role="status" aria-label={t('delivery.compare')} className="lucide-inline motion-safe:animate-spin" />
          : delta.isError ? <p role="alert">{t('delivery.missing')}</p>
          : diff && <>
            {fallback === command && command && <code className="break-all select-all">{command}</code>}
            {diff.dirty && <p className="delivery-caution" role="status">{t('delivery.dirty')}</p>}
            {diff.files.length ? <ul aria-label={t('delivery.compare')}>
              {diff.files.map((file, i) => <li key={file.path + ':' + i}>
                <bdi>{file.path}</bdi>
                <span>{file.added == null ? '—' : '+' + fmtNumber(file.added)}</span>
                <span>{file.removed == null ? '—' : '−' + fmtNumber(file.removed)}</span>
              </li>)}
            </ul> : <p>{t('delivery.same')}</p>}
            <p>{t('delivery.compareNote')}</p>
          </>}
      </>}
    </div>}
  </>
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
            <span>{fmtNumber(passed)} / {fmtNumber(run.task_details.length)}</span>
          </div>
          <p className="delivery-location" title={run.work_dir}>
            {[run.branch_name, run.work_dir].filter(Boolean).join(' · ')}
          </p>
        </div>
        <Btn type="button" onClick={() => download(run, t('delivery.agentReport'))}>
          <Download className="lucide-inline" aria-hidden />{t('delivery.evidence')}
        </Btn>
      </div>
      <Checkpoints key={run.task_id + ':' + run.task_details.map(s => s.checkpoint_head).join(':')} run={run} />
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
