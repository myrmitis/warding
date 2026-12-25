import { useEffect, useId, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, Check, FileCode2, FileSearch, History, LoaderCircle, Undo2, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import './ReviewDesk.css'
import { formatHandoffTime, readHandoffClock } from '../lib/handoffClock'
import type { HandoffPhase, HandoffReading } from '../types'
import { useRoutingHarnesses } from '../hooks/useChatHarness'
import { api, ApiError } from '../api/client'
import { Btn, Checkbox, Input } from './ui'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from './ui/dialog'

type Props = { slot: string; project: string; author: string; busy: boolean; compact: boolean; visible?: boolean; onVisible?: (open: boolean) => void }
type Finding = { file: string; side: 'old' | 'new'; line: number; title: string; detail: string }
type Snapshot = { revision: string; goal: string; files: Record<string, string> }
type Decision = Snapshot & {
  reason?: 'risk' | 'breadth' | 'size'
  id: string
  decision: '' | 'accepted' | 'requested'
  picks: number[]
  findings: Finding[]
  summary: string
}
type Desk = { history: Decision[]; running: boolean }
type Action = 'run' | 'stop' | 'accept' | 'fix'
function Diff({ file, patch, focus }: { file: string; patch: string; focus?: Finding }) {
  let old = 0,
    next = 0
  return (
    <section className="min-w-0 overflow-hidden rounded-lg border border-border bg-card">
      <div className="flex items-center gap-2 border-b border-border bg-bg-accent px-3 py-2 text-[13px] font-semibold">
        <FileCode2 className="lucide-inline shrink-0 text-muted" aria-hidden />
        <span className="break-all">{file}</span>
      </div>
      <div className="overflow-x-auto py-2 font-mono text-[13px] leading-7">
        <div className="min-w-full w-max">
          {patch
            .slice(patch.indexOf('\n@@ ') + 1)
            .replace(/\n$/, '')
            .split('\n')
            .map((line, i) => {
              const header = line.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)/)
              if (header) {
                old = Number(header[1])
                next = Number(header[2])
                return (
                  <div key={i} className="px-3 text-muted bg-bg-accent whitespace-pre">
                    {line}
                  </div>
                )
              }
              const plus = line.startsWith('+'),
                minus = line.startsWith('-'),
                comment = line.startsWith('\\')
              const a = plus || comment ? null : old++,
                b = minus || comment ? null : next++
              const hit = focus?.file === file && focus.line === (focus.side === 'old' ? a : b)
              return (
                <div
                  key={i}
                  data-review-hit={hit || undefined}
                  className={
                    'flex whitespace-pre pr-3 ' +
                    (hit
                      ? 'bg-accent-subtle text-accent font-semibold '
                      : plus
                        ? 'bg-ok-subtle text-ok'
                        : minus
                          ? 'bg-danger-subtle text-danger'
                          : 'text-text')
                  }
                >
                  <span className="w-10 shrink-0 select-none text-right text-muted">{a}</span>
                  <span className="mr-4 w-10 shrink-0 select-none text-right text-muted">{b}</span>
                  <span>{line}</span>
                </div>
              )
            })}
        </div>
      </div>
    </section>
  )
}

function reason(error: unknown) {
  if (error instanceof ApiError) {
    try {
      return JSON.parse(error.body).reason as string
    } catch {
      return 'provider'
    }
  }
  return 'provider'
}

type PairProps = Pick<Props, 'slot' | 'project' | 'author' | 'busy'> & {
  status?: string
  timing?: HandoffReading | null
  enabled: boolean
  auto?: boolean
  choose?: (auto: boolean) => void
  faster?: { model: string; pick: (model: string) => void }
  toggle: () => void
  read: () => void
}

function HandoffTime({ timing }: { timing: HandoffReading }) {
  const { t } = useTranslation()
  const [tick, setTick] = useState({ sample: -1, delta: 0 })
  const { phase, elapsed_ms: sample } = timing
  useEffect(() => {
    if (!phase) return
    const start = performance.now()
    const timer = window.setInterval(() => {
      setTick({ sample, delta: performance.now() - start })
    }, 500)
    return () => window.clearInterval(timer)
  }, [phase, sample])
  const elapsed = phase && tick.sample === sample ? tick.delta : 0
  const live = readHandoffClock(timing, 0, elapsed)
  const labels: Record<HandoffPhase, string> = {
    startup: t('studio.startupTime'),
    writing: t('studio.writingTime'),
    approval: t('studio.approvalTime'),
    checking: t('studio.checkingTime'),
    review: t('studio.reviewTime'),
  }
  const phases = (Object.keys(labels) as HandoffPhase[]).filter(key => live.durations_ms[key] !== undefined || key === phase)
  return (
    <details className="handoff-time">
      <summary>
        <span>{t('studio.elapsedTime')}</span>
        <b>{formatHandoffTime(live.elapsed_ms)}</b>
        {phase === 'approval' && timing.approval_ms != null && (
          <span className="text-warn">{t('studio.approvalLeft', { time: formatHandoffTime(timing.approval_ms - elapsed) })}</span>
        )}
      </summary>
      <dl>
        {phases.map(key => (
          <div key={key} data-live={key === phase || undefined}>
            <dt>{labels[key]}</dt>
            <dd>{formatHandoffTime(live.durations_ms[key] ?? 0)}</dd>
          </div>
        ))}
      </dl>
    </details>
  )
}

export function PairBar({ slot, project, author, status, timing, busy, enabled, auto = false, choose, faster, toggle, read }: PairProps) {
  const { t } = useTranslation()
  const hint = useId()
  const client = useQueryClient()
  const { data: routing } = useRoutingHarnesses()
  const name = (id: string) => routing?.chat?.choices.find((choice) => choice.id === id)?.label ?? id
  const reviewer = author === 'claude' ? 'codex' : 'claude'
  const active = status === 'writing' || status === 'running'
  const ready = status === 'ready'
  const revision = timing?.retry_revision
  const stage = timing?.phase === 'startup' ? t('studio.startupTime')
    : timing?.phase === 'approval' ? t('studio.approvalTime')
    : timing?.phase === 'checking' ? t('studio.checkingTime')
    : status === 'writing' ? t('studio.writing') : t('studio.reviewing')
  const login = status === 'auth_claude' || status === 'auth_codex' ? timing?.login : ''
  const notice = Boolean(login) || status === 'login_timeout' || status === 'stopped' || status === 'small' || status === 'failed' || status === 'unchanged' || status === 'check'
  const key = ['review-desk', slot, project, author]
  const review = useQuery<Desk>({
    queryKey: key,
    queryFn: () => api.chatReview(slot, { action: 'read' }),
    enabled: ready,
    retry: false,
    staleTime: 0,
  })
  const result = ready && !review.isFetching ? review.data?.history[0] : undefined
  const dismiss = useMutation({
    mutationFn: () => api.chatReview(slot, { action: active ? 'stop' : 'dismiss' }),
    onSettled: () => { void client.invalidateQueries({ queryKey: key }) },
    retry: false,
  })
  const retry = useMutation({
    mutationFn: (revision: string) => api.chatReview(slot, { action: 'retry', revision }),
    retry: false,
    onSettled: () => { void client.invalidateQueries({ queryKey: key }) },
  })
  const rationale = result?.reason === 'risk' ? t('studio.risk')
    : result?.reason === 'breadth' ? t('studio.breadth')
    : result?.reason === 'size' ? t('studio.size') : null
  const blocked = login ? t('studio.reviewSignIn', { login })
    : status === 'login_timeout' ? t('studio.reviewTimeout')
    : status === 'stopped' ? t('reviewDesk.stopped')
    : timing?.writer_failed ? t('studio.writerFailed')
    : status === 'small' ? t('studio.small')
    : status === 'failed' ? t('studio.reviewFailed')
    : status === 'unchanged' ? t('studio.unchanged') : t('studio.needsPreview')
  if (busy && !status) return null
  return (
    <section className="pair-bar" data-active={active || ready || enabled || auto || undefined}>
      <div className="pair-line">
        {active || ready ? (
          <span className="pair-phase" role="status">
            {ready ? <Check className="lucide-inline" aria-hidden="true" /> : <LoaderCircle className="lucide-inline motion-safe:animate-spin" aria-hidden="true" />}
            {ready ? t('studio.ready') : stage}
          </span>
        ) : (
          <div className="review-choice" role="group" aria-label={t('reviewDesk.title')}>
            <Btn type="button" disabled={busy} aria-pressed={!auto && !enabled} onClick={() => choose?.(false)}>{t('studio.solo')}</Btn>
            <Btn type="button" disabled={busy} aria-pressed={auto && !enabled} aria-describedby={!notice && auto && !enabled ? hint : undefined} onClick={() => choose?.(true)}>{t('studio.auto')}</Btn>
            <Btn type="button" disabled={busy} className="pair-toggle" aria-pressed={enabled} aria-describedby={!notice && enabled ? hint : undefined} onClick={toggle}>
              {t('studio.pair')}
            </Btn>
          </div>
        )}
        <span className="pair-route" aria-hidden="true">
          <span data-live={status === 'writing' || undefined}>{name(author)}</span>
          {(auto || enabled || active || ready || revision) && <>
            <ArrowRight className="lucide-inline" aria-hidden="true"/>
            <span data-live={(status === 'running' && timing?.phase !== 'checking') || undefined}>{name(reviewer)}</span>
          </>}
        </span>
        {ready && auto && <Btn type="button" disabled={busy} onClick={() => choose?.(false)}>{t('studio.solo')}</Btn>}
        {ready && <Btn type="button" className="pair-read" onClick={read}>{t('studio.open')} <ArrowRight className="lucide-inline" aria-hidden="true" /></Btn>}
        {(active || notice) && <Btn type="button" className="pair-dismiss" disabled={dismiss.isPending} onClick={() => dismiss.mutate()} aria-label={active ? t('reviewDesk.stop') : t('app.dismiss')} title={active ? t('reviewDesk.stop') : t('app.dismiss')}><X className="lucide-inline" aria-hidden="true"/></Btn>}
      </div>
      {timing && (active || ready || notice) && <HandoffTime timing={timing} />}
      {!active && !ready && !notice && (enabled || auto) && (
        <p id={hint}>{enabled ? t('studio.handoff', { agent: name(reviewer) }) : t('studio.rule', { agent: name(reviewer) })}</p>
      )}
      {!busy && !active && !ready && !notice && (enabled || auto) && faster && (
        <Btn type="button" className="pair-speed" onClick={() => faster.pick(faster.model)}>
          {t('studio.faster', { model: faster.model })}
        </Btn>
      )}
      {notice && <div className="handoff-recovery">
        <p role="status">{blocked}</p>
        {revision && (
          <Btn type="button" disabled={busy || retry.isPending}
            onClick={() => retry.mutate(revision)}>
            {t('studio.retryReview')}
          </Btn>
        )}
        {retry.isError && reason(retry.error) === 'provider' && <p role="alert">{t('reviewDesk.invalid')}</p>}
        {retry.isError && reason(retry.error) === 'busy' && <p role="alert">{t('reviewDesk.busy')}</p>}
      </div>}
      {ready && rationale && <p>{rationale}</p>}
      {result && !result.decision && <Btn type="button" className="pair-summary" onClick={read}>{result.findings[0]?.title || result.summary}</Btn>}
      {dismiss.isError && <p role="alert">{t('reviewDesk.invalid')}</p>}
    </section>
  )
}

export default function ReviewDesk({ slot, project, author, busy, compact, visible, onVisible }: Props) {
  const { t } = useTranslation()
  const id = useId()
  const reviewer = author === 'codex' ? 'claude' : 'codex'
  const client = useQueryClient()
  const [localOpen, setLocalOpen] = useState(false)
  const open = visible ?? localOpen
  const setOpen = onVisible ?? setLocalOpen
  const { data: routing } = useRoutingHarnesses({ enabled: open })
  const label = (name: string) => routing?.chat?.choices.find((choice) => choice.id === name)?.label ?? name
  const [draft, setDraft] = useState(false)
  const [goal, setGoal] = useState('')
  const [excluded, setExcluded] = useState<string[]>([])
  const [picks, setPicks] = useState<number[]>([])
  const [focus, setFocus] = useState<Finding>()
  const [older, setOlder] = useState('')
  const body = useRef<HTMLDivElement>(null)
  const key = ['review-desk', slot, project, author]
  const desk = useQuery<Desk>({
    queryKey: key,
    queryFn: () => api.chatReview(slot, { action: 'read' }),
    enabled: open,
    retry: false,
    refetchInterval: (q) => (q.state.data?.running ? 1800 : false),
  })
  const history = desk.data?.history ?? []
  const latest = history[0]
  const decision = draft ? undefined : (history.find((d) => d.id === older) ?? latest)
  const previous = !!decision && decision !== latest
  const git = useQuery({
    queryKey: ['git-status', project],
    queryFn: () => api.projectGitStatus(project),
    enabled: open && !decision,
    refetchOnWindowFocus: true,
    staleTime: 0,
    retry: false,
  })
  const files = Array.from(
    new Set((git.data?.files ?? []).filter((f) => f.status !== '?').map((f) => f.path)),
  )
  const paths = files.filter((f) => !excluded.includes(f))
  const selection = { paths, author, project }
  const preview = useQuery<Snapshot>({
    queryKey: [...key, 'preview', paths],
    queryFn: () => api.chatReview(slot, { action: 'preview', ...selection }),
    enabled: open && !decision && paths.length > 0 && paths.length <= 12,
    retry: false,
    staleTime: 0,
  })
  const snapshot = decision ?? preview.data
  const run = useMutation({
    retry: false,
    mutationFn: async (action: Action): Promise<Desk> => {
      if (action === 'fix') {
        await api.sendReviewFix(slot, decision!.id, picks)
        return api.chatReview(slot, { action: 'read' })
      }
      return api.chatReview(
        slot,
        action === 'run'
          ? { action, ...selection, goal, revision: preview.data!.revision }
          : { action, id: decision?.id },
      )
    },
    onSuccess: (data, action) => {
      client.setQueryData(key, data)
      setDraft(false)
      setPicks([])
      setOlder('')
      setFocus(undefined)
      if (action === 'fix') setOpen(false)
    },
    onSettled: () => {
      void client.invalidateQueries({ queryKey: key, exact: true })
    },
  })
  const stop = useMutation({
    mutationFn: () => api.chatReview(slot, { action: 'stop' }),
    retry: false,
    onSettled: () => {
      void client.invalidateQueries({ queryKey: key, exact: true })
    },
  })
  const reviewing = (run.isPending && run.variables === 'run') || desk.data?.running
  const locked = run.isPending || reviewing
  const error = run.error || stop.error || desk.error || (!decision && (git.error || preview.error))
  const why = reason(error)
  const startOver = () => {
    setDraft(true)
    setGoal(decision?.goal ?? goal)
    setOlder('')
    setFocus(undefined)
    setPicks([])
    setExcluded(files.filter((f) => decision && !Object.prototype.hasOwnProperty.call(decision.files, f)))
    run.reset()
    void client.invalidateQueries({ queryKey: ['git-status', project] })
    void client.invalidateQueries({ queryKey: [...key, 'preview'] })
  }
  const selected = (index: number) =>
    decision?.decision ? decision.picks.includes(index) : picks.includes(index)
  const showFinding = (finding: Finding) => {
    setFocus(finding)
    requestAnimationFrame(() =>
      body.current
        ?.querySelector('[data-review-hit]')
        ?.scrollIntoView({ block: 'center', inline: 'nearest' }),
    )
  }
  const title = t('reviewDesk.title')
  return (
    <Dialog open={open} onOpenChange={(value) => {
      if (!value) {
        setDraft(false)
        setOlder('')
        setPicks([])
        setFocus(undefined)
      }
      setOpen(value)
    }}>
      <DialogTrigger asChild>
        <Btn
          className="desk-handoff pointer-events-auto shrink-0 bg-card px-2 py-1 text-[12px] font-medium"
          aria-label={title}
          title={title}
        >
          {reviewing ? (
            <LoaderCircle className="lucide-inline motion-safe:animate-spin" aria-hidden />
          ) : (
            <FileSearch className="lucide-inline text-accent" aria-hidden />
          )}
          {!compact && <span>{title}</span>}
          {!compact && routing && <span className="desk-reviewer"><ArrowRight className="lucide-inline" aria-hidden />{label(reviewer)}</span>}
          {!!latest && !latest.decision && <span className="size-1.5 rounded-full bg-accent" />}
        </Btn>
      </DialogTrigger>
      <DialogContent
        maxWidth={1120}
        style={{ width: 'min(1120px, 96vw)' }}
        className="review-desk h-[min(82dvh,720px)]"
      >
        <DialogHeader>
          <FileSearch className="lucide-inline text-accent" aria-hidden />
          <DialogTitle className="review-heading">{title}</DialogTitle>
          <div className="hidden items-center gap-2 text-[13px] text-muted sm:flex">
            {label(author)}
            <ArrowRight className="lucide-inline" aria-hidden />
            {label(reviewer)}
          </div>
        </DialogHeader>
        <DialogBody ref={body} className="bg-bg p-0">
          <div className="grid min-h-full min-w-0 grid-cols-1 md:grid-cols-[minmax(0,1.65fr)_minmax(300px,1fr)]">
            <div className="min-w-0 space-y-4 p-4 md:p-6">
              {!decision && (
                <div className="flex flex-wrap gap-2">
                  {files.map((path, index) => (
                    <label
                      htmlFor={id + 'file' + index}
                      key={path}
                      className="inline-flex max-w-full cursor-pointer items-center gap-2 rounded-md border border-border bg-card px-2 py-1.5 text-[12px]"
                    >
                      <Checkbox
                        id={id + 'file' + index}
                        disabled={locked}
                        checked={!excluded.includes(path)}
                        onChange={() => {
                          run.reset()
                          setExcluded((prev) =>
                            prev.includes(path) ? prev.filter((p) => p !== path) : [...prev, path],
                          )
                        }}
                      />
                      <span className="truncate" title={path}>
                        {path}
                      </span>
                    </label>
                  ))}
                </div>
              )}
              {!decision && (!files.length || !paths.length || paths.length > 12) && !git.isFetching && (
                <p className="text-[13px] text-muted">{t('reviewDesk.scope')}</p>
              )}
              {snapshot &&
                Object.entries(snapshot.files).map(([file, patch]) => (
                  <Diff key={file} file={file} patch={patch} focus={focus ?? decision?.findings[0]} />
                ))}
            </div>
            <div className="min-w-0 border-t border-border bg-card p-5 md:border-l md:border-t-0 md:p-6">
              <div className="sticky top-5 space-y-4">
                <div className="flex items-center justify-between gap-2 text-[12px] text-muted">
                  <span>{label(reviewer)}</span>
                  <code>{snapshot?.revision.slice(0, 10)}</code>
                </div>
                {!decision ? (
                  <>
                    <label htmlFor={id + 'goal'} className="block space-y-2">
                      <span className="text-[15px] font-semibold text-text">{t('reviewDesk.goal')}</span>
                      <Input
                        id={id + 'goal'}
                        value={goal}
                        maxLength={1200}
                        disabled={locked}
                        placeholder={t('reviewDesk.optional')}
                        className="w-full"
                        onChange={(e) => {
                          setGoal(e.target.value)
                          run.reset()
                        }}
                      />
                    </label>
                    <p className="text-[13px] leading-relaxed text-muted">
                      {t('reviewDesk.notice', { agent: label(reviewer) })}
                    </p>
                  </>
                ) : (
                  <>
                    {decision.goal && (
                      <h3 className="review-heading break-words text-[19px] font-semibold leading-snug text-text">
                        {decision.goal}
                      </h3>
                    )}
                    <p className="whitespace-pre-wrap break-words text-[14px] leading-relaxed text-text">
                      {decision.summary}
                    </p>
                    {decision.findings.map((finding, i) => (
                      <section key={i} className="space-y-2 border-t border-border pt-4">
                        <Btn
                          onClick={() => showFinding(finding)}
                          className="max-w-full border-none p-0 font-mono text-[12px] text-accent"
                        >
                          <span className="truncate">
                            {finding.file}:{finding.line}
                          </span>
                        </Btn>
                        <label
                          htmlFor={id + 'note' + i}
                          className="flex items-start gap-2 text-[15px] font-semibold text-text"
                        >
                          <Checkbox
                            id={id + 'note' + i}
                            checked={selected(i)}
                            disabled={!!decision.decision || previous || locked}
                            style={{ marginTop: 4 }}
                            onChange={() =>
                              setPicks((prev) =>
                                prev.includes(i) ? prev.filter((p) => p !== i) : [...prev, i],
                              )
                            }
                          />
                          <span className="break-words">{finding.title}</span>
                        </label>
                        <p className="whitespace-pre-wrap break-words text-[14px] leading-relaxed text-muted">
                          {finding.detail}
                        </p>
                      </section>
                    ))}
                    {decision.decision && (
                      <p className="text-[13px] font-medium text-accent">
                        {decision.decision === 'accepted'
                          ? t('reviewDesk.accepted')
                          : t('reviewDesk.requested')}
                      </p>
                    )}
                    {!!decision.findings.length && !decision.decision && !previous && (
                      <p className="text-[12px] text-muted">{t('reviewDesk.select')}</p>
                    )}
                  </>
                )}
                {(history.length > 1 || (!!latest && draft)) && (
                  <div className="flex flex-wrap items-center gap-1 text-muted">
                    <History className="lucide-inline" aria-hidden />
                    {history.map((d, i) => (
                      <Btn
                        key={d.id}
                        disabled={locked}
                        aria-pressed={d === decision}
                        onClick={() => {
                          setDraft(false)
                          setOlder(d.id)
                          run.reset()
                          setPicks([])
                          setFocus(undefined)
                        }}
                        className={'font-mono text-[11px] ' + (d === decision ? 'text-accent' : 'text-muted')}
                      >
                        {i === 0 ? t('reviewDesk.latest') : d.revision.slice(0, 7)}
                      </Btn>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </div>
        </DialogBody>
        <DialogFooter className="flex-wrap">
          <div role="status" className="mr-auto min-w-0 flex-1 basis-44 text-[13px] text-muted">
            {reviewing ? (
              t('reviewDesk.reading', { agent: label(reviewer) })
            ) : error ? (
              <span className="text-danger">
                {why === 'changed'
                  ? t('reviewDesk.changed')
                  : why === 'scope'
                    ? t('reviewDesk.scope')
                    : why === 'busy'
                      ? t('reviewDesk.busy')
                      : why === 'invalid' || why === 'tool'
                        ? t('reviewDesk.invalid')
                        : why === 'stopped' || why === 'timeout'
                          ? t('reviewDesk.stopped')
                          : t('reviewDesk.unavailable', {
                              agent: label(reviewer),
                              login: reviewer === 'claude' ? 'claude auth login' : 'codex login',
                            })}
              </span>
            ) : busy ? (
              t('reviewDesk.busy')
            ) : previous ? (
              t('reviewDesk.previous')
            ) : null}
          </div>
          {reviewing ? (
            <Btn disabled={stop.isPending} onClick={() => stop.mutate()}>
              {t('reviewDesk.stop')}
            </Btn>
          ) : (
            <>
              {(decision || !!error) && (
                <Btn disabled={locked} onClick={startOver}>
                  {t('reviewDesk.refresh')}
                </Btn>
              )}
              {!decision ? (
                <Btn
                  primary
                  disabled={
                    locked ||
                    busy ||
                    !preview.data ||
                    preview.isFetching ||
                    !!preview.error ||
                    git.isFetching ||
                    !!git.error ||
                    !paths.length ||
                    paths.length > 12
                  }
                  onClick={() => run.mutate('run')}
                >
                  {t('reviewDesk.ask', { agent: label(reviewer) })}
                  <ArrowRight className="lucide-inline" aria-hidden />
                </Btn>
              ) : (
                !decision.decision &&
                !previous &&
                (picks.length ? (
                  <Btn primary disabled={locked || busy} onClick={() => run.mutate('fix')}>
                    <Undo2 className="lucide-inline" aria-hidden />
                    {t('reviewDesk.send', { agent: label(author) })}
                  </Btn>
                ) : (
                  <Btn primary disabled={locked || busy} onClick={() => run.mutate('accept')}>
                    <Check className="lucide-inline" aria-hidden />
                    {t('reviewDesk.accept')}
                  </Btn>
                ))
              )}
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
