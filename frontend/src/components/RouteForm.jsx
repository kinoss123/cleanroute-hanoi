import { useState } from 'react'
import { isoToLocalInput, localInputToIso, MODE_LABELS } from '../lib/format.js'

const MODE_ICONS = { motorcycle: '🛵', ebike: '⚡', bicycle: '🚲', walk: '🚶' }
const OFFSETS = [0, 30, 60, 120, 180, 240, 300, 360]

function PointField({ label, cls, value, presets, active, onPickMode, onSet }) {
  const text = value ? (value.name || `${value.lat.toFixed(5)}, ${value.lon.toFixed(5)}`) : ''
  return (
    <div className="field">
      <label>
        <span className={`dot ${cls}`}>{label === 'From' ? 'A' : 'B'}</span>
        {label}
      </label>
      <div className="point-row">
        <input readOnly value={text} placeholder="Click the map or pick a place" aria-label={`${label} location`}
          onFocus={onPickMode} className={active ? 'active' : ''} />
        <button type="button" className={`icon-btn ${active ? 'on' : ''}`} onClick={onPickMode}
          title="Pick on map" aria-pressed={active}>📍</button>
      </div>
      <select value="" onChange={(e) => {
        const p = presets[Number(e.target.value)]
        if (p) onSet({ lat: p.lat, lon: p.lon, name: p.name })
      }} aria-label={`${label}: choose a place`}>
        <option value="">Choose a place…</option>
        {presets.map((p, i) => <option key={p.name} value={i}>{p.name}</option>)}
      </select>
    </div>
  )
}

export default function RouteForm({
  origin, destination, setOrigin, setDestination, pickTarget, setPickTarget, mode, setMode,
  departure, setDeparture, presets, onSubmit, loading, horizonEnd,
}) {
  const [custom, setCustom] = useState(departure.kind === 'custom')
  const locate = () => {
    if (!navigator.geolocation) return
    navigator.geolocation.getCurrentPosition(
      (p) => setOrigin({ lat: p.coords.latitude, lon: p.coords.longitude, name: 'My location' }),
      () => alertless('Location permission denied'),
      { enableHighAccuracy: true, timeout: 8000 },
    )
  }
  const maxInput = horizonEnd ? isoToLocalInput(horizonEnd) : undefined
  return (
    <form className="card form" onSubmit={(e) => { e.preventDefault(); onSubmit() }}>
      <PointField label="From" cls="a" value={origin} presets={presets} active={pickTarget === 'origin'}
        onPickMode={() => setPickTarget(pickTarget === 'origin' ? null : 'origin')} onSet={setOrigin} />
      <div className="swap-row">
        <button type="button" className="link-btn" onClick={locate}>Use my location</button>
        <button type="button" className="link-btn" onClick={() => { setOrigin(destination); setDestination(origin) }}
          disabled={!origin && !destination}>⇅ Swap</button>
      </div>
      <PointField label="To" cls="b" value={destination} presets={presets} active={pickTarget === 'destination'}
        onPickMode={() => setPickTarget(pickTarget === 'destination' ? null : 'destination')} onSet={setDestination} />

      <div className="field">
        <label>Travel mode</label>
        <div className="segmented" role="radiogroup" aria-label="Travel mode">
          {Object.keys(MODE_LABELS).map((m) => (
            <button key={m} type="button" role="radio" aria-checked={mode === m} className={mode === m ? 'on' : ''}
              onClick={() => setMode(m)}>
              <span aria-hidden>{MODE_ICONS[m]}</span> {MODE_LABELS[m]}
            </button>
          ))}
        </div>
      </div>

      <div className="field">
        <label htmlFor="dep">Departure</label>
        <div className="point-row">
          {!custom ? (
            <select id="dep" value={departure.offset ?? 0} onChange={(e) => setDeparture({ kind: 'offset', offset: Number(e.target.value) })}>
              {OFFSETS.map((o) => <option key={o} value={o}>{o === 0 ? 'Now' : `In ${o < 60 ? `${o} min` : `${o / 60} h`}`}</option>)}
            </select>
          ) : (
            <input id="dep" type="datetime-local" max={maxInput}
              value={departure.iso ? isoToLocalInput(departure.iso) : ''}
              onChange={(e) => setDeparture({ kind: 'custom', iso: localInputToIso(e.target.value) })} />
          )}
          <button type="button" className="icon-btn" title={custom ? 'Quick choices' : 'Exact time'}
            onClick={() => { setCustom(!custom); setDeparture({ kind: 'offset', offset: 0 }) }}>{custom ? '⏱' : '📅'}</button>
        </div>
        <small className="muted">Hanoi time (UTC+7). Forecasts reach up to 6 hours ahead.</small>
      </div>

      <button type="submit" className="primary" disabled={!origin || !destination || loading}>
        {loading ? <span className="spinner" aria-hidden /> : null}
        {loading ? 'Finding routes…' : 'Compare routes'}
      </button>
    </form>
  )
}

function alertless(msg) {
  console.warn(msg)
}
