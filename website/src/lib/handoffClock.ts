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

const clockNumber = new Intl.NumberFormat('en-US', { useGrouping: false })

export function formatHandoffTime(ms: number): string {
  const seconds = Number.isFinite(ms) && ms > 0 ? Math.floor(ms / 1000) : 0
  const minutes = Math.floor(seconds / 60)
  const hours = Math.floor(minutes / 60)
  const mm = clockNumber.format(minutes % 60)
  const ss = clockNumber.format(seconds % 60).padStart(2, '0')
  return hours > 0 ? `${clockNumber.format(hours)}:${mm.padStart(2, '0')}:${ss}` : `${mm}:${ss}`
}
