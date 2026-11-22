import { describe, expect, it } from 'vitest'
import { pmColor } from './colors.js'
import { fmtDistance, fmtDuration, fmtExtraTime, fmtSigned, fmtTime, isoToLocalInput, localInputToIso } from './format.js'

describe('format', () => {
  it('shows Hanoi local time', () => {
    expect(fmtTime('2026-10-20T10:00:00Z')).toBe('17:00')
  })
  it('round-trips datetime-local values as Hanoi time', () => {
    const iso = localInputToIso('2026-10-20T17:30')
    expect(iso).toBe('2026-10-20T10:30:00.000Z')
    expect(isoToLocalInput(iso)).toBe('2026-10-20T17:30')
  })
  it('formats durations, distances and deltas', () => {
    expect(fmtDuration(59 * 60)).toBe('59 min')
    expect(fmtDuration(95 * 60)).toBe('1 h 35 min')
    expect(fmtDistance(850)).toBe('850 m')
    expect(fmtDistance(7300)).toBe('7.3 km')
    expect(fmtSigned(-10.8)).toBe('−11%')
    expect(fmtSigned(0)).toBe('0%')
    expect(fmtExtraTime(9)).toBe('+9 s')
    expect(fmtExtraTime(180)).toBe('+3 min')
  })
})

describe('colours', () => {
  it('maps concentrations onto the scale', () => {
    expect(pmColor(0)).toEqual([34, 197, 94])
    expect(pmColor(null)).toBeNull()
    expect(pmColor(1000)).toEqual([127, 29, 29])
    const mid = pmColor(30)
    expect(mid[0]).toBeGreaterThan(240)
  })
})
