import { useRef, useState } from 'react'
import type { KeyboardEvent, PointerEvent } from 'react'
import { CORNER_NAMES, projectedLines } from '../courtModel'
import type { Pt } from '../courtModel'
import { CornerDiagram } from './AngleGuide'

interface Props {
  imageUrl: string
  width: number
  height: number
  initial?: Pt[] | null
  busy: boolean
  error: string | null
  onSubmit: (corners: Pt[]) => void
}

const LABELS: Record<(typeof CORNER_NAMES)[number], string> = {
  'far-left': 'far left', 'far-right': 'far right', 'near-right': 'near right', 'near-left': 'near left',
}
const ZOOM = 4

/** Click the four outer court corners on the empty-court image; drag or use arrow keys to adjust. */
export function CornerPicker({ imageUrl, width, height, initial, busy, error, onSubmit }: Props) {
  const [points, setPoints] = useState<Pt[]>(initial?.length === 4 ? initial : [])
  const [dragging, setDragging] = useState<number | null>(null)
  const [selected, setSelected] = useState<number | null>(null)
  const [cursor, setCursor] = useState<Pt | null>(null)
  const svgRef = useRef<SVGSVGElement>(null)

  const r = width / 110 // handle radius in image pixels
  const lines = points.length === 4 ? projectedLines(points) : []
  const next = points.length

  const toImage = (e: { clientX: number; clientY: number }): Pt | null => {
    const svg = svgRef.current
    const m = svg?.getScreenCTM()
    if (!svg || !m) return null
    const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(m.inverse())
    return [Math.min(width, Math.max(0, p.x)), Math.min(height, Math.max(0, p.y))]
  }

  const onPointerDown = (e: PointerEvent<SVGSVGElement>) => {
    const p = toImage(e)
    if (!p || busy) return
    // Grab the nearest handle if the press is on one, otherwise place the next corner.
    let best = -1
    let bestD = Infinity
    points.forEach(([x, y], i) => {
      const d = Math.hypot(x - p[0], y - p[1])
      if (d < bestD) { best = i; bestD = d }
    })
    if (best >= 0 && bestD < r * 2.2) {
      setDragging(best)
      setSelected(best)
      e.currentTarget.setPointerCapture(e.pointerId)
    } else if (points.length < 4) {
      setPoints([...points, p])
      setSelected(points.length)
    }
  }

  const onPointerMove = (e: PointerEvent<SVGSVGElement>) => {
    const p = toImage(e)
    setCursor(p)
    if (dragging !== null && p) setPoints((pts) => pts.map((q, i) => (i === dragging ? p : q)))
  }

  const nudge = (i: number, e: KeyboardEvent) => {
    const step = e.shiftKey ? 5 : 1
    const d: Record<string, Pt> = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }
    const v = d[e.key]
    if (!v) return
    e.preventDefault()
    setPoints((pts) => pts.map((q, j) => (j === i ? [q[0] + v[0], q[1] + v[1]] : q)))
  }

  const scene = (handles: boolean, scale = 1) => (
    <>
      <image href={imageUrl} width={width} height={height} />
      {points.length > 1 && (
        <polygon points={points.map((p) => p.join(',')).join(' ')} className="picker-outline"
          strokeWidth={(width / 400) / scale} />
      )}
      {lines.map(([a, b], i) => (
        <line key={i} x1={a[0]} y1={a[1]} x2={b[0]} y2={b[1]} className="picker-line" strokeWidth={(width / 500) / scale} />
      ))}
      {handles && points.map(([x, y], i) => (
        <g key={i} className={i === selected ? 'picker-handle selected' : 'picker-handle'} tabIndex={0}
          role="button" aria-label={`${LABELS[CORNER_NAMES[i]]} corner at ${Math.round(x)}, ${Math.round(y)}. Arrow keys move it.`}
          onFocus={() => setSelected(i)} onKeyDown={(e) => nudge(i, e)}>
          <circle cx={x} cy={y} r={r} strokeWidth={r / 4} />
          <text x={x} y={y - r * 1.5} textAnchor="middle" fontSize={r * 1.6}>{i + 1}</text>
        </g>
      ))}
      {!handles && points.map(([x, y], i) => (
        <circle key={i} cx={x} cy={y} r={1.2 / scale * (width / 640)} className="picker-dot" />
      ))}
    </>
  )

  const loupe = cursor ?? (selected !== null ? points[selected] : null)
  const lw = width / ZOOM
  const lh = lw * 0.75

  return (
    <div className="corner-picker">
      <div className="picker-stage">
        <svg ref={svgRef} viewBox={`0 0 ${width} ${height}`} className="picker-svg"
          onPointerDown={onPointerDown} onPointerMove={onPointerMove}
          onPointerUp={() => setDragging(null)} onPointerLeave={() => { if (dragging === null) setCursor(null) }}
          style={{ cursor: points.length < 4 ? 'crosshair' : dragging !== null ? 'grabbing' : 'default' }}>
          {scene(true)}
        </svg>
        {loupe && (
          <svg viewBox={`${loupe[0] - lw / 2} ${loupe[1] - lh / 2} ${lw} ${lh}`} aria-hidden
            className={`picker-loupe ${loupe[0] > width / 2 ? 'left' : 'right'} ${loupe[1] < height / 2 ? 'bottom' : 'top'}`}>
            {scene(false, ZOOM)}
            <line x1={loupe[0] - lw} y1={loupe[1]} x2={loupe[0] + lw} y2={loupe[1]} className="loupe-cross" strokeWidth={lw / 300} />
            <line x1={loupe[0]} y1={loupe[1] - lh} x2={loupe[0]} y2={loupe[1] + lh} className="loupe-cross" strokeWidth={lw / 300} />
          </svg>
        )}
      </div>

      <div className="picker-side">
        <h2>Mark the court</h2>
        <p className="hint">
          Click the four <strong>outer</strong> corners of the court (where the outermost lines meet), in this order.
          If a corner is hidden behind a player, place it where the lines would meet.
        </p>
        <CornerDiagram active={Math.min(next, 3)} done={next} />
        {next < 4 ? (
          <p className="picker-prompt">Click corner {next + 1}: <strong>{LABELS[CORNER_NAMES[next]]}</strong></p>
        ) : (
          <p className="picker-prompt">
            Check the red lines: they should sit on the court's white lines. Drag a corner, or select it and
            use the arrow keys, to adjust. Small errors are corrected automatically.
          </p>
        )}
        <div className="row">
          <button onClick={() => { setPoints((p) => p.slice(0, -1)); setSelected(null) }} disabled={!points.length || busy}>
            Undo
          </button>
          <button onClick={() => { setPoints([]); setSelected(null) }} disabled={!points.length || busy}>Start over</button>
        </div>
        {error && <p className="form-error" role="alert">{error}</p>}
        <button className="primary big" disabled={points.length !== 4 || busy} onClick={() => onSubmit(points)}>
          {busy ? 'Starting…' : 'Start the analysis'}
        </button>
      </div>
    </div>
  )
}
