# B4 — Frontend web application

React 18 + Vite + Leaflet, plain JavaScript, no UI framework. Source in `frontend/src/`.

```bash
cd frontend
npm ci
npm run dev                       # http://localhost:5173, proxies /api -> http://localhost:8000
VITE_USE_MOCK_API=true npm run dev # no backend needed: in-browser mock API (synthetic data)
npm run build                     # static files in dist/
npx vitest run                    # unit tests (formatting, colour scale, Hanoi time handling)
```

## Requirements → implementation

| Requirement (handover B4) | Where |
|---|---|
| Map of inner Hanoi, study area outline | `MapView.jsx` (Leaflet, dashed box = study area) |
| Sensors if appropriate | About tab → "Show sensor locations" (from `/pollution/sensors`) |
| PM2.5 heatmap + update time | `ForecastBar.jsx` (grid rendered to a smoothed image overlay), `StatusBar.jsx` |
| Enter or pick origin/destination | Click map, drag pins A/B, preset places, "Use my location" |
| Choose mode and departure | Segmented control (motorbike, e-bike, bicycle, walk); "Now / in 30 min … 6 h" or exact Hanoi time |
| Fastest / Cleanest / Balanced, clearly distinguished | Blue / green / purple; selected route solid on top, others dashed; click a line or a card to select |
| Distance, duration, exposure, reduction, extra time | `RouteCards.jsx` |
| Strategies giving the same route | One line on the map, badge "Same route as …", note when all three coincide |
| Current map + forecast steps to 6 h, timestamp and freshness | Slider with play button, local time and lead time; freshness light in the header |
| Departure-time recommendation | "Departure time" tab: window 1–6 h, step 15/30/60 min, bars per option, best highlighted, click to use |
| Missing sensors, expired prediction, low-confidence areas | Warning list from the API; hatched cells on the heatmap; route badges; recommendation marked *indicative* |
| "Estimated exposure ≠ inhaled dose" | Footer on every screen, About tab, recommendation text |
| Desktop and mobile | Sidebar on desktop; bottom sheet with handle on ≤ 820 px, map fitted around the sheet |
| Loading, error, empty states | Spinners, error card with a hint per error code, empty-state card |
| Mock API and real backend | `api/client.js` switches on `VITE_USE_MOCK_API` |

## Consistency of forecast versions

Once routes are shown, the heatmap is requested with the routes' `forecast_version`, so the map and
the routes always come from the same forecast. The status is polled every 60 s; if a newer version
appears, the header offers "New forecast available — refresh" instead of silently mixing versions.
If the pinned version has been evicted on the server (409), the routes are cleared.

## Times

All API times are UTC. The UI shows Asia/Ho_Chi_Minh time; the exact-time picker is interpreted as
Hanoi time (UTC+7) regardless of the browser's timezone (`lib/format.js`, unit-tested).

## Map tiles

Defaults to the public OpenStreetMap tile server, which is fine for development and demos but has a
usage policy that rules out heavy production use. Set `VITE_TILE_URL` / `VITE_TILE_ATTRIBUTION` to
another provider for a public deployment.

## Screenshots

Taken with headless Chrome against the real backend on the synthetic demo graph with mock data.
Map tiles are missing because the build machine could not reach the tile server; with internet the
streets appear under the heatmap.

| | |
|---|---|
| ![routes](screenshots/desktop_routes.png) | ![departure](screenshots/desktop_departure.png) |
| ![pm colour](screenshots/desktop_route_pm_colour.png) | ![mobile](screenshots/mobile_routes.png) |
