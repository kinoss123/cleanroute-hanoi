import { fmtTime, minutesAgo } from '../lib/format.js'

const LEVEL_LABEL = { fresh: 'Up to date', stale: 'Getting old', expired: 'Expired', unavailable: 'Unavailable' }

export function Warnings({ warnings }) {
  const list = (warnings || []).filter((w, i, a) => a.findIndex((x) => x.code === w.code) === i)
  if (!list.length) return null
  return (
    <ul className="warnings" aria-live="polite">
      {list.map((w) => (
        <li key={w.code} className={`w-${w.level || 'warning'}`}>
          <span aria-hidden>{w.level === 'info' ? 'ℹ️' : '⚠️'}</span> {w.message}
        </li>
      ))}
    </ul>
  )
}

export default function StatusBar({ status, newVersion, onReload, error }) {
  if (error) {
    return <div className="status status-expired" role="status">⚠️ {error}</div>
  }
  if (!status) return <div className="status" role="status"><span className="spinner dark" /> Loading forecast…</div>
  const fr = status.freshness || {}
  const age = minutesAgo(status.generated_at)
  return (
    <div className={`status status-${fr.level}`} role="status">
      <div className="status-main">
        <span className={`light l-${fr.level}`} aria-hidden />
        <span>
          <strong>Forecast: {LEVEL_LABEL[fr.level] || fr.level}</strong>
          {status.generated_at && <> · updated {fmtTime(status.generated_at)} ({age} min ago)</>}
        </span>
        {status.is_mock && <span className="badge mock" title="Pollution values are synthetic test data">MOCK DATA</span>}
      </div>
      {newVersion && (
        <button type="button" className="link-btn small" onClick={onReload}>New forecast available — refresh</button>
      )}
    </div>
  )
}
