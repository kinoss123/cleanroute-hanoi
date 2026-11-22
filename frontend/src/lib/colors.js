// PM2.5 colour scale (ug/m3). Bands follow the familiar 24-h concentration
// breakpoints but this is a concentration scale, not an AQI.
export const PM_STOPS = [
  [0, [34, 197, 94]],
  [12, [132, 204, 22]],
  [25, [250, 204, 21]],
  [35.5, [249, 115, 22]],
  [55.5, [220, 38, 38]],
  [150.5, [147, 51, 234]],
  [250.5, [127, 29, 29]],
]

export const LEGEND_TICKS = [0, 12, 25, 35.5, 55.5, 150.5]

export function pmColor(v) {
  if (v == null || Number.isNaN(v)) return null
  if (v <= PM_STOPS[0][0]) return PM_STOPS[0][1]
  for (let i = 1; i < PM_STOPS.length; i++) {
    const [x1, c1] = PM_STOPS[i]
    const [x0, c0] = PM_STOPS[i - 1]
    if (v <= x1) {
      const t = (v - x0) / (x1 - x0)
      return c0.map((a, k) => Math.round(a + t * (c1[k] - a)))
    }
  }
  return PM_STOPS[PM_STOPS.length - 1][1]
}

export const pmCss = (v) => {
  const c = pmColor(v)
  return c ? `rgb(${c[0]},${c[1]},${c[2]})` : '#9ca3af'
}

export const STRATEGY_COLORS = { fastest: '#2563eb', cleanest: '#059669', balanced: '#9333ea' }

// Draw a forecast grid (rows south->north) into a data URL for L.imageOverlay.
// One pixel per cell first, then scaled up with smoothing so cells blend;
// low-confidence cells get a diagonal hatch drawn on top.
export function gridToDataUrl(values, confidence, lowConf, { opacity = 0.55, hatchLowConfidence = true, scale = 8 } = {}) {
  const nrows = values.length
  const ncols = values[0].length
  const small = document.createElement('canvas')
  small.width = ncols
  small.height = nrows
  const sctx = small.getContext('2d')
  const img = sctx.createImageData(ncols, nrows)
  for (let r = 0; r < nrows; r++) {
    const y = nrows - 1 - r // north at the top of the image
    for (let c = 0; c < ncols; c++) {
      const col = pmColor(values[r][c])
      const i = (y * ncols + c) * 4
      if (!col) { img.data[i + 3] = 0; continue }
      img.data[i] = col[0]; img.data[i + 1] = col[1]; img.data[i + 2] = col[2]
      img.data[i + 3] = Math.round(255 * opacity)
    }
  }
  sctx.putImageData(img, 0, 0)
  const big = document.createElement('canvas')
  big.width = ncols * scale
  big.height = nrows * scale
  const ctx = big.getContext('2d')
  ctx.imageSmoothingEnabled = true
  ctx.imageSmoothingQuality = 'high'
  ctx.drawImage(small, 0, 0, big.width, big.height)
  if (hatchLowConfidence && confidence) {
    ctx.save()
    ctx.beginPath()
    let any = false
    for (let r = 0; r < nrows; r++) {
      for (let c = 0; c < ncols; c++) {
        if (confidence[r][c] < lowConf) { ctx.rect(c * scale, (nrows - 1 - r) * scale, scale, scale); any = true }
      }
    }
    if (any) {
      ctx.clip()
      ctx.strokeStyle = 'rgba(55, 65, 81, 0.55)'
      ctx.lineWidth = 1.2
      ctx.beginPath()
      for (let k = -big.height; k < big.width; k += 5) {
        ctx.moveTo(k, big.height)
        ctx.lineTo(k + big.height, 0)
      }
      ctx.stroke()
    }
    ctx.restore()
  }
  return big.toDataURL()
}
