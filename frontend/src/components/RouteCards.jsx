import { useState } from 'react'
import { STRATEGY_COLORS } from '../lib/colors.js'
import { fmtDistance, fmtDuration, fmtExtraTime, fmtSigned, STRATEGY_LABELS } from '../lib/format.js'

const DESCRIPTIONS = {
  fastest: 'Shortest estimated travel time.',
  cleanest: 'Lowest estimated PM2.5 exposure.',
  balanced: 'Trade-off between time and exposure.',
}

function Card({ strategy, route, isFastest, selected, onSelect, others }) {
  const [open, setOpen] = useState(false)
  const v = route.vs_fastest || {}
  const color = STRATEGY_COLORS[strategy]
  const same = others.length ? `Same route as ${others.map((s) => STRATEGY_LABELS[s]).join(' & ')}` : null
  return (
    <div className={`route-card ${selected ? 'selected' : ''}`} style={{ '--accent': color }}
      onClick={onSelect} role="button" tabIndex={0} aria-pressed={selected}
      onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onSelect() } }}>
      <div className="rc-head">
        <span className="swatch" />
        <strong>{STRATEGY_LABELS[strategy]}</strong>
        <span className="muted small">{DESCRIPTIONS[strategy]}</span>
      </div>
      <div className="rc-metrics">
        <div><span className="big">{fmtDuration(route.duration_s)}</span><span className="muted small">{fmtDistance(route.distance_m)}</span></div>
        <div>
          <span className="big">{route.exposure != null ? Math.round(route.exposure).toLocaleString('en') : '–'}</span>
          <span className="muted small">µg/m³·min est. exposure{route.mean_pm25 != null ? ` · avg ${route.mean_pm25} µg/m³` : ''}</span>
        </div>
      </div>
      {!isFastest && route.exposure != null && (
        <div className="rc-delta">
          <span className={v.exposure_reduction_pct > 0 ? 'good' : ''}>{fmtSigned(-v.exposure_reduction_pct, '%', 0)} exposure</span>
          <span className={v.extra_time_s > 0 ? 'warn' : ''}>{fmtExtraTime(v.extra_time_s)}</span>
          <span className="muted">{fmtSigned(v.extra_distance_m / 1000, ' km', 1)}</span>
        </div>
      )}
      <div className="badges">
        {same && <span className="badge">{same}</span>}
        {route.reliability?.level === 'low' && <span className="badge warn">Low forecast confidence</span>}
        {v.difference_exceeds_uncertainty === false && <span className="badge info">Difference within forecast uncertainty</span>}
        {route.reliability?.beyond_forecast_horizon && <span className="badge warn">Trip ends after forecast horizon</span>}
      </div>
      {route.steps?.length > 0 && (
        <button type="button" className="link-btn small" onClick={(e) => { e.stopPropagation(); setOpen(!open) }}>
          {open ? 'Hide' : 'Show'} streets ({route.steps.length})
        </button>
      )}
      {open && (
        <ol className="steps">
          {route.steps.map((s, i) => <li key={i}><span>{s.name}</span><span className="muted">{fmtDistance(s.distance_m)}</span></li>)}
        </ol>
      )}
    </div>
  )
}

export default function RouteCards({ result, selectedId, onSelect }) {
  const [why, setWhy] = useState(false)
  if (!result) return null
  const byId = Object.fromEntries(result.routes.map((r) => [r.id, r]))
  const order = ['fastest', 'balanced', 'cleanest'].filter((s) => result.by_strategy[s])
  const rec = result.recommendation
  return (
    <div className="card">
      {rec && (
        <div className={`recommendation conf-${rec.confidence}`}>
          <strong>{rec.confidence === 'none' ? 'Fastest route only' : `Suggested: ${STRATEGY_LABELS[rec.strategy]}`}</strong>
          {rec.confidence === 'low' && <span className="badge warn">indicative</span>}
          <p>{rec.message}</p>
        </div>
      )}
      {result.all_identical && <p className="muted small">All strategies give the same route for this trip.</p>}
      <div className="route-list">
        {order.map((s) => {
          const r = byId[result.by_strategy[s]]
          const others = r.strategies.filter((x) => x !== s)
          return <Card key={s} strategy={s} route={r} isFastest={s === 'fastest'} others={others}
            selected={selectedId === r.id} onSelect={() => onSelect(r.id)} />
        })}
      </div>
      {result.balanced?.explanation && (
        <div className="why">
          <button type="button" className="link-btn small" onClick={() => setWhy(!why)}>{why ? '▾' : '▸'} How was Balanced chosen?</button>
          {why && <p className="small">{result.balanced.explanation}</p>}
        </div>
      )}
      <p className="muted tiny">Computed in {Math.round(result.computation_ms)} ms{result.cached ? ' (cached)' : ''} · forecast {result.forecast?.version || 'n/a'}</p>
    </div>
  )
}
