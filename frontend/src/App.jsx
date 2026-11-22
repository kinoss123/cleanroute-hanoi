import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, usingMockApi } from './api/client.js'
import DeparturePanel from './components/DeparturePanel.jsx'
import ForecastBar from './components/ForecastBar.jsx'
import MapView from './components/MapView.jsx'
import RouteCards from './components/RouteCards.jsx'
import RouteForm from './components/RouteForm.jsx'
import StatusBar, { Warnings } from './components/StatusBar.jsx'
import { fmtDateTime } from './lib/format.js'

const STATUS_POLL_MS = 60_000

const ERROR_HINTS = {
  OUTSIDE_STUDY_AREA: 'CleanRoute only covers inner Hanoi (dashed box on the map).',
  OUTSIDE_NETWORK: 'Move the point closer to a road that this travel mode may use.',
  NO_ROUTE: 'Try another travel mode or move the points; some roads are closed to this mode.',
  DEPARTURE_OUT_OF_RANGE: 'Pick a departure within the next 6 hours.',
  NETWORK: 'Check your connection and try again.',
}

function nearestStep(steps, iso) {
  if (!steps?.length) return 0
  const t = new Date(iso).getTime()
  let best = 0
  steps.forEach((s, i) => { if (Math.abs(new Date(s) - t) < Math.abs(new Date(steps[best]) - t)) best = i })
  return best
}

export default function App() {
  const [meta, setMeta] = useState(null)
  const [status, setStatus] = useState(null)
  const [statusError, setStatusError] = useState(null)
  const [sensors, setSensors] = useState([])
  const [showSensors, setShowSensors] = useState(false)
  const [heatmap, setHeatmap] = useState(null)
  const [heatLoading, setHeatLoading] = useState(false)
  const [showHeatmap, setShowHeatmap] = useState(true)
  const [step, setStep] = useState(0)

  const [origin, setOrigin] = useState(null)
  const [destination, setDestination] = useState(null)
  const [pickTarget, setPickTarget] = useState('origin')
  const [mode, setMode] = useState('motorcycle')
  const [departure, setDeparture] = useState({ kind: 'offset', offset: 0 })

  const [result, setResult] = useState(null)
  const [routeError, setRouteError] = useState(null)
  const [loading, setLoading] = useState(false)
  const [selectedId, setSelectedId] = useState(null)
  const [colorByPm, setColorByPm] = useState(false)
  const [tab, setTab] = useState('routes')
  const [sheetOpen, setSheetOpen] = useState(true)
  const resultsRef = useRef(null)

  useEffect(() => {
    if (result && resultsRef.current) resultsRef.current.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }, [result])

  // ---------------------------------------------------------------- bootstrap + polling
  const loadStatus = useCallback(async () => {
    try {
      const s = await api.status()
      setStatus(s)
      setStatusError(null)
    } catch (e) {
      setStatusError(e.code === 'NETWORK' ? 'Cannot reach the CleanRoute server.' : e.message)
    }
  }, [])

  useEffect(() => {
    api.meta().then(setMeta).catch(() => {})
    api.sensors().then((d) => setSensors(d.sensors || [])).catch(() => {})
    loadStatus()
    const id = setInterval(loadStatus, STATUS_POLL_MS)
    return () => clearInterval(id)
  }, [loadStatus])

  // the heatmap follows the routes' forecast version when routes are shown, so one view never mixes versions
  const pinnedVersion = result?.forecast?.version || null
  const mapVersion = pinnedVersion || status?.forecast_version || null
  const steps = useMemo(() => {
    if (pinnedVersion && heatmap?.forecast_version === pinnedVersion) return heatmap.steps
    return status?.steps || heatmap?.steps || []
  }, [pinnedVersion, heatmap, status])

  useEffect(() => {
    if (!mapVersion || !showHeatmap) return
    let cancelled = false
    setHeatLoading(true)
    api.map({ step, version: mapVersion })
      .then((m) => { if (!cancelled) setHeatmap(m) })
      .catch((e) => {
        if (cancelled) return
        if (e.code === 'FORECAST_VERSION_UNAVAILABLE') setResult(null) // routes' version was evicted
      })
      .finally(() => { if (!cancelled) setHeatLoading(false) })
    return () => { cancelled = true }
  }, [step, mapVersion, showHeatmap])

  const newVersion = !!(result && status?.forecast_version && status.forecast_version !== result.forecast?.version)

  // ---------------------------------------------------------------- routing
  const departureIso = useCallback(() => {
    if (departure.kind === 'custom' && departure.iso) return departure.iso
    return new Date(Date.now() + (departure.offset || 0) * 60000).toISOString()
  }, [departure])

  const findRoutes = useCallback(async (o = origin, d = destination) => {
    if (!o || !d) return
    setLoading(true)
    setRouteError(null)
    setPickTarget(null)
    try {
      const dep = departureIso()
      const r = await api.routes({ origin: { lat: o.lat, lon: o.lon }, destination: { lat: d.lat, lon: d.lon }, mode, departure_time: dep })
      setResult(r)
      setSelectedId(r.by_strategy.balanced || r.by_strategy.fastest)
      setStep(nearestStep(status?.steps, dep))
      setTab('routes')
      setSheetOpen(true)
    } catch (e) {
      setResult(null)
      setRouteError({ message: e.message, hint: ERROR_HINTS[e.code], code: e.code })
    } finally {
      setLoading(false)
    }
  }, [origin, destination, mode, departureIso, status])

  const onPick = useCallback((p, target) => {
    const t = target || (!origin ? 'origin' : !destination ? 'destination' : null)
    if (!t) return
    const named = { ...p, name: null }
    if (t === 'origin') setOrigin(named)
    else setDestination(named)
    setPickTarget(t === 'origin' && !destination ? 'destination' : null)
    if (result) {
      const o = t === 'origin' ? named : origin
      const d = t === 'destination' ? named : destination
      findRoutes(o, d)
    }
  }, [origin, destination, result, findRoutes])

  const pollutionEnabled = status?.freshness?.pollution_recommendations_enabled !== false
  const warnings = result ? result.warnings : status?.freshness?.warnings

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="logo" aria-hidden>◐</span>
          <div>
            <h1>CleanRoute</h1>
            <span className="muted small">PM2.5-aware routes · inner Hanoi</span>
          </div>
        </div>
        <StatusBar status={status} error={statusError} newVersion={newVersion} onReload={() => findRoutes()} />
      </header>

      <main className="layout">
        <section className={`panel ${sheetOpen ? 'open' : 'closed'}`} aria-label="Route planner">
          <button type="button" className="sheet-handle" onClick={() => setSheetOpen(!sheetOpen)} aria-label="Toggle panel">
            <span />
          </button>
          {usingMockApi && <div className="banner mock">Frontend mock API — synthetic routes and pollution, no backend.</div>}
          {meta?.graph?.source_note?.toUpperCase().includes('SYNTHETIC') && (
            <div className="banner mock">Demo road network: synthetic streets, not the real Hanoi map.</div>
          )}
          <nav className="tabs" role="tablist">
            {[['routes', 'Routes'], ['departure', 'Departure time'], ['about', 'About']].map(([k, label]) => (
              <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? 'on' : ''} onClick={() => setTab(k)}>{label}</button>
            ))}
          </nav>

          {tab === 'routes' && (
            <>
              <RouteForm origin={origin} destination={destination} setOrigin={setOrigin} setDestination={setDestination}
                pickTarget={pickTarget} setPickTarget={setPickTarget} mode={mode} setMode={setMode}
                departure={departure} setDeparture={setDeparture} presets={meta?.presets || []}
                onSubmit={() => findRoutes()} loading={loading} horizonEnd={status?.steps?.at(-1)} />
              {routeError && (
                <div className="card error-card" role="alert">
                  <strong>Could not compute routes.</strong>
                  <p>{routeError.message}</p>
                  {routeError.hint && <p className="small muted">{routeError.hint}</p>}
                </div>
              )}
              {!result && !routeError && !loading && (
                <div className="card empty">
                  <p><strong>Where are you going?</strong></p>
                  <p className="small muted">Click the map to set start (A) and destination (B), or choose a place. Drag the pins to adjust.</p>
                </div>
              )}
              {result && (
                <>
                  <p className="small muted" ref={resultsRef}>Departure {fmtDateTime(result.request.departure_time)} (Hanoi time)</p>
                  <Warnings warnings={warnings} />
                  <RouteCards result={result} selectedId={selectedId} onSelect={setSelectedId} />
                  <label className="toggle small">
                    <input type="checkbox" checked={colorByPm} onChange={(e) => setColorByPm(e.target.checked)} />
                    Colour the selected route by forecast PM2.5
                  </label>
                </>
              )}
            </>
          )}

          {tab === 'departure' && (
            <DeparturePanel origin={origin} destination={destination} mode={mode} enabled={pollutionEnabled}
              onChoose={(iso) => { setDeparture({ kind: 'custom', iso }); setTab('routes') }} />
          )}

          {tab === 'about' && (
            <div className="card about">
              <h3>What the numbers mean</h3>
              <ul>
                {(meta?.assumptions || []).map((a) => <li key={a} className="small">{a}</li>)}
              </ul>
              <p className="small"><strong>Exposure</strong> = Σ (forecast PM2.5 on a street × minutes spent on it), in µg/m³·min.
                A lower number means the route passes through air that is forecast to be cleaner, for less time. It is not a health
                measurement and does not say how much you breathe in.</p>
              <h3>Data</h3>
              <p className="small">Forecast: {status?.forecast_version || '–'} ({status?.source || '–'}){status?.is_mock ? ' — MOCK DATA' : ''}.<br />
                Road network: {meta?.graph?.source_file || '–'}, built {meta?.graph?.built_at ? fmtDateTime(meta.graph.built_at) : '–'}.<br />
                Map data © OpenStreetMap contributors.</p>
              <label className="toggle small">
                <input type="checkbox" checked={showSensors} onChange={(e) => setShowSensors(e.target.checked)} /> Show sensor locations ({sensors.length})
              </label>
            </div>
          )}
          <footer className="disclaimer tiny">Estimated ambient exposure from a forecast, not the dose you inhale. Travel times assume typical speeds, not live traffic.</footer>
        </section>

        <section className="map-wrap">
          <MapView bbox={meta?.study_area?.bbox} heatmap={heatmap} showHeatmap={showHeatmap} result={result}
            selectedId={selectedId} onSelectRoute={setSelectedId} colorByPm={colorByPm}
            origin={origin} destination={destination} pickTarget={pickTarget} onPick={onPick}
            sensors={sensors} showSensors={showSensors} />
          {pickTarget && <div className="pick-hint">Click the map to set {pickTarget === 'origin' ? 'start (A)' : 'destination (B)'}</div>}
          <ForecastBar steps={steps} step={Math.min(step, Math.max(0, steps.length - 1))} setStep={setStep} heatmap={heatmap}
            loading={heatLoading} showHeatmap={showHeatmap} setShowHeatmap={setShowHeatmap} pinnedVersion={pinnedVersion} />
        </section>
      </main>
    </div>
  )
}
