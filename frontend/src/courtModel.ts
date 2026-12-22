// BWF court model and a 4-point homography, matching backend/pipeline/court.py:
// origin at the net centre, +x to the right as seen from the camera, +y towards the far baseline.

export type Pt = [number, number]

export const HALF_L = 13.4 / 2
export const HALF_W = 6.1 / 2
const SINGLES_HALF_W = HALF_W - 0.46
const SHORT_SERVICE = 1.98
const DOUBLES_LONG_SERVICE = HALF_L - 0.76

/** Outer corners in the order the user clicks them: far-left, far-right, near-right, near-left. */
export const CORNER_NAMES = ['far-left', 'far-right', 'near-right', 'near-left'] as const
export const COURT_CORNERS: Pt[] = [[-HALF_W, HALF_L], [HALF_W, HALF_L], [HALF_W, -HALF_L], [-HALF_W, -HALF_L]]

export const COURT_LINES: [Pt, Pt][] = [
  [[-HALF_W, HALF_L], [HALF_W, HALF_L]],
  [[-HALF_W, -HALF_L], [HALF_W, -HALF_L]],
  [[-HALF_W, -HALF_L], [-HALF_W, HALF_L]],
  [[HALF_W, -HALF_L], [HALF_W, HALF_L]],
  [[-SINGLES_HALF_W, -HALF_L], [-SINGLES_HALF_W, HALF_L]],
  [[SINGLES_HALF_W, -HALF_L], [SINGLES_HALF_W, HALF_L]],
  [[-HALF_W, SHORT_SERVICE], [HALF_W, SHORT_SERVICE]],
  [[-HALF_W, -SHORT_SERVICE], [HALF_W, -SHORT_SERVICE]],
  [[-HALF_W, DOUBLES_LONG_SERVICE], [HALF_W, DOUBLES_LONG_SERVICE]],
  [[-HALF_W, -DOUBLES_LONG_SERVICE], [HALF_W, -DOUBLES_LONG_SERVICE]],
  [[0, SHORT_SERVICE], [0, HALF_L]],
  [[0, -SHORT_SERVICE], [0, -HALF_L]],
]
export const NET_LINE: [Pt, Pt] = [[-HALF_W, 0], [HALF_W, 0]]

/** 3x3 homography (row-major, h33 = 1) mapping src[i] -> dst[i]; null if the points are degenerate. */
export function homography(src: Pt[], dst: Pt[]): number[] | null {
  const A: number[][] = []
  for (let i = 0; i < 4; i++) {
    const [x, y] = src[i]
    const [u, v] = dst[i]
    A.push([x, y, 1, 0, 0, 0, -u * x, -u * y, u])
    A.push([0, 0, 0, x, y, 1, -v * x, -v * y, v])
  }
  // Gaussian elimination with partial pivoting on the 8x9 augmented matrix.
  for (let c = 0; c < 8; c++) {
    let p = c
    for (let r = c + 1; r < 8; r++) if (Math.abs(A[r][c]) > Math.abs(A[p][c])) p = r
    if (Math.abs(A[p][c]) < 1e-12) return null
    ;[A[c], A[p]] = [A[p], A[c]]
    for (let r = 0; r < 8; r++) {
      if (r === c) continue
      const f = A[r][c] / A[c][c]
      for (let k = c; k < 9; k++) A[r][k] -= f * A[c][k]
    }
  }
  return [...A.map((row, i) => row[8] / A[i][i]), 1]
}

export function project(H: number[], [x, y]: Pt): Pt | null {
  const w = H[6] * x + H[7] * y + H[8]
  if (w <= 1e-9) return null // behind the camera
  return [(H[0] * x + H[1] * y + H[2]) / w, (H[3] * x + H[4] * y + H[5]) / w]
}

/** Court line segments in image pixels for the given clicked corners (court -> image). */
export function projectedLines(corners: Pt[]): [Pt, Pt][] {
  const H = homography(COURT_CORNERS, corners)
  if (!H) return []
  const lines: [Pt, Pt][] = []
  for (const [a, b] of [...COURT_LINES, NET_LINE]) {
    const pa = project(H, a)
    const pb = project(H, b)
    if (pa && pb) lines.push([pa, pb])
  }
  return lines
}
