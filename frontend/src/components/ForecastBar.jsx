import { useEffect, useRef, useState } from 'react'
import { LEGEND_TICKS, pmCss } from '../lib/colors.js'
import { fmtTime } from '../lib/format.js'

export function Legend() {
  const grad = `linear-gradient(90deg, ${[0, 8, 18, 30, 45, 80, 150, 250].map((v) => pmCss(v)).join(',')})`
  return (
    <div className="legend" aria-label="PM2.5 colour scale">
      <div className="legend-bar" style={{ background: grad }} />
      <div className="legend-ticks">{LEGEND_TICKS.map((t) => <span key={t}>{Math.round(t)}</span>)}<span>µg/m³</span></div>
      <div className="legend-note"><span className="hatch" /> hatched = low forecast confidence</div>
    </div>
  )
}

export default function ForecastBar({ steps, step, setStep, heatmap, loading, showHeatmap, setShowHeatmap, pinnedVersion }) {
  const [playing, setPlaying] = useState(false)
  const timer = useRef(null)
  useEffect(() => {
    if (!playing) return undefined
    timer.current = setInterval(() => setStep((s) => (s + 1) % steps.length), 1400)
    return () => clearInterval(timer.current)
  }, [playing, steps.length, setStep])
  if (!steps?.length) return null
  const lead = Math.round((new Date(steps[step]) - new Date(steps[0])) / 60000)
  return (
    <div className="forecast-bar">
      <div className="fb-row">
        <label className="toggle">
          <input type="checkbox" checked={showHeatmap} onChange={(e) => setShowHeatmap(e.target.checked)} /> PM2.5 map
        </label>
        <button type="button" className="icon-btn" onClick={() => setPlaying(!playing)} aria-label={playing ? 'Pause' : 'Play forecast'}
          disabled={!showHeatmap}>{playing ? '⏸' : '▶'}</button>
        <input type="range" min={0} max={steps.length - 1} value={step} disabled={!showHeatmap}
          onChange={(e) => { setPlaying(false); setStep(Number(e.target.value)) }} aria-label="Forecast time" />
        <span className="fb-time">
          <strong>{fmtTime(steps[step])}</strong>
          <span className="muted small">{lead === 0 ? 'now' : `+${lead >= 60 ? `${(lead / 60).toFixed(lead % 60 ? 1 : 0)} h` : `${lead} min`}`}</span>
        </span>
        {loading && <span className="spinner dark" aria-label="loading" />}
      </div>
      {showHeatmap && <Legend />}
      {pinnedVersion && heatmap && <div className="tiny muted">Map shows forecast {heatmap.forecast_version} (same version as the routes).</div>}
    </div>
  )
}
