import { useEffect, useRef } from 'react'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { gridToDataUrl, pmCss, STRATEGY_COLORS } from '../lib/colors.js'

const TILE_URL = import.meta.env.VITE_TILE_URL || 'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png'
const TILE_ATTR = import.meta.env.VITE_TILE_ATTRIBUTION || '&copy; OpenStreetMap contributors'

const pin = (label, cls) => L.divIcon({ className: '', html: `<div class="pin ${cls}"><span>${label}</span></div>`, iconSize: [30, 30], iconAnchor: [15, 36] })

function primaryStrategy(route) {
  for (const s of ['balanced', 'cleanest', 'fastest']) if (route.strategies.includes(s)) return s
  return route.strategies[0]
}

export default function MapView({
  bbox, heatmap, showHeatmap, result, selectedId, onSelectRoute, colorByPm, origin, destination,
  pickTarget, onPick, sensors, showSensors,
}) {
  const el = useRef(null)
  const map = useRef(null)
  const layers = useRef({})
  const pickRef = useRef({ pickTarget, onPick })
  pickRef.current = { pickTarget, onPick }

  // init once
  useEffect(() => {
    const m = L.map(el.current, { zoomControl: true, preferCanvas: false, minZoom: 11, maxZoom: 19 })
    L.tileLayer(TILE_URL, { attribution: TILE_ATTR, maxZoom: 19 }).addTo(m)
    const b = bbox || [20.975, 105.77, 21.085, 105.88]
    m.fitBounds([[b[0], b[1]], [b[2], b[3]]])
    L.rectangle([[b[0], b[1]], [b[2], b[3]]], { color: '#0f766e', weight: 1.5, dashArray: '6 6', fill: false, interactive: false }).addTo(m)
    m.on('click', (e) => {
      const { pickTarget: t, onPick: cb } = pickRef.current
      cb?.({ lat: e.latlng.lat, lon: e.latlng.lng }, t)
    })
    layers.current.routes = L.layerGroup().addTo(m)
    layers.current.markers = L.layerGroup().addTo(m)
    layers.current.sensors = L.layerGroup()
    map.current = m
    setTimeout(() => m.invalidateSize(), 50)
    const ro = new ResizeObserver(() => m.invalidateSize())
    ro.observe(el.current)
    return () => { ro.disconnect(); m.remove() }
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  // cursor while picking
  useEffect(() => {
    if (el.current) el.current.classList.toggle('picking', !!pickTarget)
  }, [pickTarget])

  // heatmap
  useEffect(() => {
    const m = map.current
    if (!m) return
    if (layers.current.heat) { m.removeLayer(layers.current.heat); layers.current.heat = null }
    if (!heatmap || !showHeatmap) return
    const url = gridToDataUrl(heatmap.values, heatmap.confidence, heatmap.low_confidence_threshold ?? 0.5)
    const [s, w, n, e] = heatmap.grid.bounds
    layers.current.heat = L.imageOverlay(url, [[s, w], [n, e]], { opacity: 1, interactive: false, className: 'heat' }).addTo(m)
    layers.current.heat.bringToBack()
  }, [heatmap, showHeatmap])

  // sensors
  useEffect(() => {
    const m = map.current
    const g = layers.current.sensors
    if (!m || !g) return
    g.clearLayers()
    for (const s of sensors || []) {
      L.circleMarker([s.lat, s.lon], {
        radius: 6, weight: 2, color: '#111827', fillColor: s.status === 'active' ? '#ffffff' : '#9ca3af', fillOpacity: 1,
      }).bindTooltip(`${s.id}${s.is_mock ? ' (mock)' : ''} · ${s.status}`).addTo(g)
    }
    if (showSensors) g.addTo(m)
    else m.removeLayer(g)
  }, [sensors, showSensors])

  // origin / destination markers
  useEffect(() => {
    const g = layers.current.markers
    if (!g) return
    g.clearLayers()
    const add = (p, label, cls, target) => {
      if (!p) return
      const mk = L.marker([p.lat, p.lon], { icon: pin(label, cls), draggable: true, keyboard: true, title: target })
      mk.on('dragend', (e) => {
        const ll = e.target.getLatLng()
        pickRef.current.onPick?.({ lat: ll.lat, lon: ll.lng }, target)
      })
      mk.addTo(g)
    }
    add(origin, 'A', 'pin-a', 'origin')
    add(destination, 'B', 'pin-b', 'destination')
  }, [origin, destination])

  // routes
  useEffect(() => {
    const m = map.current
    const g = layers.current.routes
    if (!m || !g) return
    g.clearLayers()
    if (!result?.routes?.length) return
    const ordered = [...result.routes].sort((a, b) => (a.id === selectedId) - (b.id === selectedId))
    for (const r of ordered) {
      const sel = r.id === selectedId
      const color = STRATEGY_COLORS[primaryStrategy(r)]
      const casing = L.polyline(r.geometry, { color: '#ffffff', weight: sel ? 10 : 7, opacity: sel ? 0.95 : 0.7 })
      casing.addTo(g)
      if (sel && colorByPm && r.segments?.pm25?.length) {
        const idx = r.segments.start_index
        for (let i = 0; i < idx.length; i++) {
          const end = i + 1 < idx.length ? idx[i + 1] : r.geometry.length - 1
          L.polyline(r.geometry.slice(idx[i], end + 1), { color: pmCss(r.segments.pm25[i]), weight: 6, opacity: 1 })
            .bindTooltip(`PM2.5 ≈ ${r.segments.pm25[i]} µg/m³ (forecast)`, { sticky: true }).addTo(g)
        }
      } else {
        const line = L.polyline(r.geometry, {
          color, weight: sel ? 6 : 4, opacity: sel ? 1 : 0.55, dashArray: sel ? null : '8 8',
        }).addTo(g)
        line.on('click', (e) => { L.DomEvent.stopPropagation(e); onSelectRoute?.(r.id) })
        line.bindTooltip(r.strategies.map((s) => s[0].toUpperCase() + s.slice(1)).join(' = '), { sticky: true })
      }
    }
  }, [result, selectedId, colorByPm]) // eslint-disable-line react-hooks/exhaustive-deps

  // fit to new results
  useEffect(() => {
    const m = map.current
    if (!m || !result?.routes?.length) return
    const all = result.routes.flatMap((r) => r.geometry)
    if (!all.length) return
    const mobile = window.innerWidth <= 820
    // keep the route clear of the forecast bar (top on mobile) and the bottom sheet / bar
    const opts = mobile
      ? { paddingTopLeft: [24, 110], paddingBottomRight: [24, Math.round(window.innerHeight * 0.64) + 16], maxZoom: 16 }
      : { paddingTopLeft: [40, 40], paddingBottomRight: [40, 150], maxZoom: 16 }
    m.fitBounds(L.latLngBounds(all), opts)
  }, [result])

  return <div ref={el} className="map" role="application" aria-label="Map of inner Hanoi" />
}
