import { COURT_CORNERS, COURT_LINES, HALF_W, homography, project } from '../courtModel'
import type { Pt } from '../courtModel'

// The camera view the pipeline expects, drawn from the corner positions of the test match
// (fixed camera, raised, behind one baseline, whole court in view) in a 640 x 360 frame.
const W = 640
const H = 360
const EXAMPLE: Pt[] = [[185, 121], [457, 121], [525, 345], [111, 345]]
const Hm = homography(COURT_CORNERS, EXAMPLE)!
const P = (p: Pt) => project(Hm, p)!
const path = (pts: Pt[]) => pts.map((p, i) => `${i ? 'L' : 'M'}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(' ') + ' Z'

function Court({ lineWidth = 2 }: { lineWidth?: number }) {
  const [nl, nr] = [P([-HALF_W - 0.3, 0]), P([HALF_W + 0.3, 0])]
  const netH = ((nr[0] - nl[0]) / (2 * HALF_W + 0.6)) * 1.55 * 0.6 // net height in pixels, roughly
  const surround = [P([-HALF_W - 1.5, 8.7]), P([HALF_W + 1.5, 8.7]), P([HALF_W + 1.5, -7.6]), P([-HALF_W - 1.5, -7.6])]
  return (
    <>
      <rect width={W} height={H} fill="#3a3f4a" />
      <path d={path(surround)} fill="#2f6b4f" />
      {COURT_LINES.map(([a, b], i) => {
        const [pa, pb] = [P(a), P(b)]
        return <line key={i} x1={pa[0]} y1={pa[1]} x2={pb[0]} y2={pb[1]} stroke="#f4f6f8" strokeWidth={lineWidth} />
      })}
      <path d={`M${nl[0]},${nl[1] - netH} L${nr[0]},${nr[1] - netH} L${nr[0]},${nr[1]} L${nl[0]},${nl[1]} Z`}
        fill="rgba(240,240,240,0.1)" stroke="#e8ecf3" strokeWidth={1.5} />
      <line x1={nl[0]} y1={nl[1]} x2={nl[0]} y2={nl[1] - netH} stroke="#e8ecf3" strokeWidth={3} />
      <line x1={nr[0]} y1={nr[1]} x2={nr[0]} y2={nr[1] - netH} stroke="#e8ecf3" strokeWidth={3} />
    </>
  )
}

function Player({ at, colour }: { at: Pt; colour: string }) {
  const [x, y] = P(at)
  const s = 0.45 + (y / H) * 0.9 // nearer players look bigger
  return (
    <g transform={`translate(${x},${y}) scale(${s})`}>
      <ellipse cx={0} cy={0} rx={12} ry={4} fill="rgba(0,0,0,0.35)" />
      <rect x={-7} y={-44} width={14} height={30} rx={6} fill={colour} />
      <rect x={-6} y={-16} width={5} height={16} rx={2} fill="#d9dde3" />
      <rect x={1} y={-16} width={5} height={16} rx={2} fill="#d9dde3" />
      <circle cx={0} cy={-52} r={7} fill="#e9c9a8" />
    </g>
  )
}

/** Example of a good camera angle, for the upload page. */
export function AngleGuide() {
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="angle-guide" role="img"
      aria-label="Example camera view: from behind and above one baseline, the whole court visible and not moving">
      <Court />
      <Player at={[0.8, 4.2]} colour="#257de0" />
      <Player at={[-0.6, -3.6]} colour="#f4f6f8" />
    </svg>
  )
}

/** Small court with the corners numbered in clicking order; `active` (0-3) is highlighted. */
export function CornerDiagram({ active, done }: { active: number; done: number }) {
  return (
    <svg viewBox={`60 80 520 290`} className="corner-diagram" role="img"
      aria-label={`Corner ${active + 1} of 4: ${['far left', 'far right', 'near right', 'near left'][active] ?? ''}`}>
      <Court lineWidth={3} />
      {EXAMPLE.map(([x, y], i) => (
        <g key={i} className={i === active ? 'corner-dot active' : i < done ? 'corner-dot done' : 'corner-dot'}>
          <circle cx={x} cy={y} r={i === active ? 20 : 15} />
          <text x={x} y={y + 7} textAnchor="middle">{i + 1}</text>
        </g>
      ))}
    </svg>
  )
}
