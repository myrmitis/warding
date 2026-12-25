import { fmtNumber } from '../i18n/format'

export type HandoffPhase = 'startup' | 'writing' | 'approval' | 'checking' | 'review'

export type HandoffClock = {
  phase: HandoffPhase | null
  elapsed_ms: number
  durations_ms: Partial<Record<HandoffPhase, number>>
}

export type HandoffReading = HandoffClock & {
  approval_ms?: number | null
  retry_revision?: string | null
  writer_failed?: boolean
  login?: string
}

export function readHandoffClock(clock: HandoffClock, receivedAt: number, now: number): HandoffClock {
  const { phase, elapsed_ms } = clock
  const durations_ms = { ...clock.durations_ms }
  const delta = now - receivedAt
  if (phase === null || !Number.isFinite(delta) || delta <= 0) {
    return { phase, elapsed_ms, durations_ms }
  }

  const advance = (ms = 0) => Math.min(Number.MAX_VALUE, ms + delta)
  durations_ms[phase] = advance(durations_ms[phase])
  return { phase, elapsed_ms: advance(elapsed_ms), durations_ms }
}

const clockNumber = (value: number, minimumIntegerDigits = 1) =>
  fmtNumber(value, { useGrouping: false, minimumIntegerDigits })

export function formatHandoffTime(ms: number): string {
  const seconds = Number.isFinite(ms) && ms > 0 ? Math.floor(ms / 1000) : 0
  const minutes = Math.floor(seconds / 60)
  const hours = Math.floor(minutes / 60)
  const mm = clockNumber(minutes % 60, hours > 0 ? 2 : 1)
  const ss = clockNumber(seconds % 60, 2)
  return [hours > 0 ? clockNumber(hours) : null, mm, ss].filter(Boolean).join(':')
}
