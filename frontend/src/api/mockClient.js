// In-browser mock of the CleanRoute API (VITE_USE_MOCK_API=true).
// MOCK DATA ONLY: lets the UI be developed without the backend. Routes are
// simple polylines between the two points, not real roads.

const BBOX = [20.975, 105.77, 21.085, 105.88]
const RES = 0.0025
const STEP_MIN = 30
const delay = (ms) => new Promise((r) => setTimeout(r, ms))

function baseTime() {
  const d = new Date()
  d.setUTCSeconds(0, 0)
  d.setUTCMinutes(Math.floor(d.getUTCMinutes() / 15) * 15)
  return d
}
const steps = () => Array.from({ length: 13 }, (_, k) => new Date(baseTime().getTime() + k * STEP_MIN * 60000).toISOString())

function field(lat, lon, t) {
  const h = (new Date(t).getUTCHours() + 7 + new Date(t).getUTCMinutes() / 60) % 24
  const diurnal = 12 * Math.exp(-((h - 8) ** 2) / 6) + 16 * Math.exp(-((h - 20) ** 2) / 9)
  let v = 34 + diurnal + 9 * (21.03 - lat) / 0.05 + 5 * (lon - 105.82) / 0.05
  for (const [hl, ho, a, s] of [[21.005, 105.84, 28, 1.3], [21.03, 105.79, 22, 1.1], [21.06, 105.85, 18, 1.5]]) {
    const dx = (lon - ho) * 104
    const dy = (lat - hl) * 111
    v += a * Math.exp(-(dx * dx + dy * dy) / (2 * s * s))
  }
  return Math.max(3, v)
}

function status() {
  const b = baseTime()
  return {
    provider: 'frontend-mock', forecast_version: `ui-mock-${b.toISOString().slice(0, 16)}`,
    generated_at: b.toISOString(), base_time: b.toISOString(), steps: steps(), is_mock: true, unit: 'ug/m3',
    freshness: { level: 'fresh', age_min: (Date.now() - b) / 60000, pollution_recommendations_enabled: true,
      warnings: [{ code: 'MOCK_DATA', level: 'info', message: 'Frontend mock API: synthetic data, no backend.' }] },
  }
}

function grid(step) {
  const s = status()
  const nrows = Math.ceil((BBOX[2] - BBOX[0] + 0.02) / RES)
  const ncols = Math.ceil((BBOX[3] - BBOX[1] + 0.02) / RES)
  const lat0 = BBOX[0] - 0.01 + RES / 2
  const lon0 = BBOX[1] - 0.01 + RES / 2
  const t = s.steps[step]
  const values = []
  const confidence = []
  for (let r = 0; r < nrows; r++) {
    const row = []
    const crow = []
    for (let c = 0; c < ncols; c++) {
      const la = lat0 + r * RES
      const lo = lon0 + c * RES
      row.push(Math.round(field(la, lo, t) * 10) / 10)
      crow.push(la > 21.065 && lo < 105.8 ? 0.35 : 0.9)
    }
    values.push(row)
    confidence.push(crow)
  }
  return {
    forecast_version: s.forecast_version, valid_time: t, step, steps: s.steps, unit: 'ug/m3', is_mock: true,
    grid: { lat0, lon0, dlat: RES, dlon: RES, nrows, ncols,
      bounds: [lat0 - RES / 2, lon0 - RES / 2, lat0 + (nrows - 0.5) * RES, lon0 + (ncols - 0.5) * RES] },
    values, confidence, low_confidence_threshold: 0.5, forecast: { version: s.forecast_version, is_mock: true, freshness: s.freshness },
  }
}

const SPEED = { motorcycle: 6.5, ebike: 5.3, bicycle: 3.7, walk: 1.3 }

function mockRoute(o, d, bend, mode, t0) {
  const pts = []
  for (let i = 0; i <= 30; i++) {
    const f = i / 30
    const off = Math.sin(Math.PI * f) * bend
    pts.push([o.lat + (d.lat - o.lat) * f - off * (d.lon - o.lon), o.lon + (d.lon - o.lon) * f + off * (d.lat - o.lat)])
  }
  let dist = 0
  let exp = 0
  const pm = []
  for (let i = 1; i < pts.length; i++) {
    const dy = (pts[i][0] - pts[i - 1][0]) * 111195
    const dx = (pts[i][1] - pts[i - 1][1]) * 103800
    const seg = Math.hypot(dx, dy) * 1.25
    const v = field(pts[i][0], pts[i][1], t0)
    dist += seg
    exp += (v * seg) / SPEED[mode] / 60
    pm.push(Math.round(v * 10) / 10)
  }
  const dur = dist / SPEED[mode]
  return { geometry: pts, distance_m: Math.round(dist), duration_s: Math.round(dur), exposure: Math.round(exp * 10) / 10,
    mean_pm25: Math.round((exp / (dur / 60)) * 10) / 10, exposure_uncertainty: Math.round(exp * 0.15),
    segments: { start_index: pm.map((_, i) => i), pm25: pm },
    steps: [{ name: 'Mock road (not real)', distance_m: Math.round(dist), duration_s: Math.round(dur) }],
    reliability: { low_confidence_share: 0, no_data_share: 0, beyond_forecast_horizon: false, level: 'ok' } }
}

export const mockApi = {
  async meta() {
    await delay(150)
    return { study_area: { bbox: BBOX, center: [21.03, 105.825] }, display_timezone: 'Asia/Ho_Chi_Minh',
      modes: ['motorcycle', 'ebike', 'bicycle', 'walk'], presets: [
        { name: 'Hoan Kiem Lake', lat: 21.0287, lon: 105.8522 }, { name: 'USTH (18 Hoang Quoc Viet)', lat: 21.0469, lon: 105.8 },
        { name: 'Times City', lat: 20.9953, lon: 105.8683 }],
      assumptions: ['Frontend mock API: routes are straight-ish lines, not roads.'],
      graph: { source_note: 'frontend mock' }, defaults: { max_time_penalty_pct: 30, low_confidence_threshold: 0.5 } }
  },
  async status() { await delay(100); return status() },
  async map({ step = 0 } = {}) { await delay(200); return grid(step) },
  async sensors() { return { sensors: [], is_mock: true } },
  async routes(body) {
    await delay(500)
    const t0 = body.departure_time || new Date().toISOString()
    const f = mockRoute(body.origin, body.destination, 0, body.mode, t0)
    const c = mockRoute(body.origin, body.destination, 0.18, body.mode, t0)
    const b = mockRoute(body.origin, body.destination, 0.07, body.mode, t0)
    const vs = (r) => ({ exposure_reduction_pct: Math.round((1 - r.exposure / f.exposure) * 1000) / 10,
      time_penalty_pct: Math.round((r.duration_s / f.duration_s - 1) * 1000) / 10, extra_time_s: r.duration_s - f.duration_s,
      extra_distance_m: r.distance_m - f.distance_m, difference_exceeds_uncertainty: false })
    const s = status()
    return {
      request: { mode: body.mode, departure_time: t0 },
      forecast: { version: s.forecast_version, generated_at: s.generated_at, is_mock: true, freshness: s.freshness },
      routes: [{ id: 'r0', strategies: ['fastest'], ...f, vs_fastest: vs(f) }, { id: 'r1', strategies: ['cleanest'], ...c, vs_fastest: vs(c) },
        { id: 'r2', strategies: ['balanced'], ...b, vs_fastest: vs(b) }],
      by_strategy: { fastest: 'r0', cleanest: 'r1', balanced: 'r2' }, all_identical: false,
      balanced: { explanation: 'Mock: no real optimisation.' },
      recommendation: { strategy: 'balanced', confidence: 'low', message: 'Mock data: illustration only.' },
      warnings: s.freshness.warnings, assumptions: ['Frontend mock API.'], computation_ms: 0, cached: false,
    }
  },
  async departure(body) {
    await delay(600)
    const st = steps()
    const opts = st.slice(0, 7).map((t) => {
      const r = mockRoute(body.origin, body.destination, 0.1, body.mode, t)
      return { departure_time: t, fastest: { duration_s: r.duration_s, exposure: Math.round(r.exposure * 1.08) },
        cleanest: { duration_s: r.duration_s, exposure: r.exposure, same_path_as_fastest: false } }
    })
    let best = 0
    opts.forEach((o, i) => { if (o.cleanest.exposure < opts[best].cleanest.exposure) best = i })
    opts.forEach((o) => { o.vs_first_option_pct = Math.round((1 - o.cleanest.exposure / opts[0].cleanest.exposure) * 1000) / 10 })
    return { options: opts, recommended_index: best, recommendation: { message: 'Mock data: illustration only.', confidence: 'low' },
      warnings: [], forecast: { version: status().forecast_version, is_mock: true } }
  },
}
