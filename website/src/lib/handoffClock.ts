import type { HandoffClock } from '../types'
import { fmtNumber } from '../i18n/format'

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
