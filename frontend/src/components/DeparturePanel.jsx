import { useState } from 'react'
import { api } from '../api/client.js'
import { fmtDuration, fmtSigned, fmtTime } from '../lib/format.js'

export default function DeparturePanel({ origin, destination, mode, enabled, onChoose }) {
  const [hours, setHours] = useState(3)
  const [stepMin, setStepMin] = useState(30)
  const [state, setState] = useState({ loading: false, error: null, data: null })

  const run = async () => {
    setState({ loading: true, error: null, data: null })
    try {
      const start = new Date()
      const data = await api.departure({
        origin, destination, mode, step_minutes: stepMin,
        window_start: start.toISOString(), window_end: new Date(start.getTime() + hours * 3600e3).toISOString(),
      })
      setState({ loading: false, error: null, data })
    } catch (e) {
      setState({ loading: false, error: e.message, data: null })
    }
  }
  const data = state.data
  const max = data ? Math.max(...data.options.map((o) => o.fastest.exposure || 0)) : 1
  return (
    <div className="card">
      <h3>When to leave?</h3>
      <p className="muted small">Compares estimated exposure for different departure times on the same trip.</p>
      <div className="dep-controls">
        <label>Within <select value={hours} onChange={(e) => setHours(Number(e.target.value))}>
          {[1, 2, 3, 4, 5, 6].map((h) => <option key={h} value={h}>{h} h</option>)}</select></label>
        <label>every <select value={stepMin} onChange={(e) => setStepMin(Number(e.target.value))}>
          {[15, 30, 60].map((m) => <option key={m} value={m}>{m} min</option>)}</select></label>
        <button type="button" className="secondary" onClick={run} disabled={!enabled || !origin || !destination || state.loading}>
          {state.loading ? 'Comparing…' : 'Compare'}
        </button>
      </div>
      {!enabled && <p className="small warn-text">Needs a valid PM2.5 forecast.</p>}
      {state.error && <p className="error small">{state.error}</p>}
      {data && (
        <>
          <ul className="dep-list">
            {data.options.map((o, i) => {
              const best = i === data.recommended_index
              return (
                <li key={o.departure_time} className={best ? 'best' : ''}>
                  <button type="button" className="dep-row" onClick={() => onChoose(o.departure_time)} title="Use this departure time">
                    <span className="dep-time">{fmtTime(o.departure_time)}</span>
                    <span className="bars">
                      <span className="bar fastest" style={{ width: `${(100 * o.fastest.exposure) / max}%` }} />
                      <span className="bar cleanest" style={{ width: `${(100 * o.cleanest.exposure) / max}%` }} />
                    </span>
                    <span className="dep-val">{Math.round(o.cleanest.exposure)}
                      <span className="muted tiny"> {i ? fmtSigned(-o.vs_first_option_pct, '%') : 'ref'}</span></span>
                    <span className="muted tiny">{fmtDuration(o.cleanest.duration_s)}</span>
                  </button>
                </li>
              )
            })}
          </ul>
          <div className="legend-inline tiny"><span className="bar fastest" /> fastest route <span className="bar cleanest" /> cleanest route (µg/m³·min)</div>
          <p className={`small recommendation-inline conf-${data.recommendation.confidence}`}>{data.recommendation.message}</p>
        </>
      )}
    </div>
  )
}
