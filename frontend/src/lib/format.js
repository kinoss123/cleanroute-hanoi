// Display helpers. Internal times are UTC ISO strings; display is Asia/Ho_Chi_Minh.
export const TZ = 'Asia/Ho_Chi_Minh'
const HANOI_OFFSET = '+07:00'

const timeFmt = new Intl.DateTimeFormat('en-GB', { timeZone: TZ, hour: '2-digit', minute: '2-digit' })
const dateTimeFmt = new Intl.DateTimeFormat('en-GB', {
  timeZone: TZ, weekday: 'short', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit',
})

export const fmtTime = (iso) => (iso ? timeFmt.format(new Date(iso)) : '–')
export const fmtDateTime = (iso) => (iso ? dateTimeFmt.format(new Date(iso)) : '–')

export function fmtDuration(seconds) {
  if (seconds == null) return '–'
  const m = Math.round(seconds / 60)
  if (m < 60) return `${m} min`
  return `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, '0')} min`
}

export function fmtDistance(m) {
  if (m == null) return '–'
  return m < 1000 ? `${Math.round(m)} m` : `${(m / 1000).toFixed(1)} km`
}

export function fmtSigned(v, unit = '%', digits = 0) {
  if (v == null) return '–'
  const r = Number(v.toFixed(digits))
  if (r === 0) return `0${unit}`
  return `${r > 0 ? '+' : '−'}${Math.abs(r).toFixed(digits)}${unit}`
}

export function fmtExtraTime(s) {
  if (s == null) return '–'
  if (Math.abs(s) < 60) return `${s >= 0 ? '+' : '−'}${Math.abs(Math.round(s))} s`
  const m = Math.round(s / 60)
  return `${m >= 0 ? '+' : '−'}${Math.abs(m)} min`
}

export function minutesAgo(iso, now = Date.now()) {
  if (!iso) return null
  return Math.max(0, Math.round((now - new Date(iso).getTime()) / 60000))
}

// "2026-10-20T17:30" typed in a datetime-local input is Hanoi local time.
export function localInputToIso(value) {
  if (!value) return null
  return new Date(`${value}:00${HANOI_OFFSET}`).toISOString()
}

export function isoToLocalInput(iso) {
  const d = new Date(new Date(iso).getTime() + 7 * 3600 * 1000)
  return d.toISOString().slice(0, 16)
}

export const MODE_LABELS = { motorcycle: 'Motorbike', ebike: 'E-bike', bicycle: 'Bicycle', walk: 'Walk' }
export const STRATEGY_LABELS = { fastest: 'Fastest', cleanest: 'Cleanest', balanced: 'Balanced' }
