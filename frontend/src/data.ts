// Types for the API payloads and the per-player lookups the viewer needs each frame.

export interface RunSummary {
  id: string
  duration_s: number | null
  players: Record<string, string>
  /** id of the saved match for this run, or null if not saved yet */
  match_id: number | null
}

export interface Match {
  id: number
  run_id: string
  name: string
  match_date: string | null
  video: string | null
  players: { P1: string | null; P2: string | null }
  metrics: Record<string, { name: string; distance_m: number | null; tracked_time_s: number | null }>
  note_count: number
  run_available: boolean
  created_at: string
  updated_at: string
}

export interface Note {
  id: number
  /** set for notes on a saved match */
  match_id?: number
  /** set for notes on a public upload */
  upload_id?: string
  body: string
  timestamp_s: number | null
  player: 'P1' | 'P2' | null
  created_at: string
  updated_at: string
}

export interface PlayerTrack {
  name: string
  shirt_colour: string
  chart_colour: string
  frames: number[]
  x: number[]
  y: number[]
  run: number[]
}

export interface Movement {
  fps: number
  frame_count: number
  duration_s: number
  min_run_s: number
  court: { length_m: number; width_m: number; singles_width_m: number }
  main_view_segments: [number, number][]
  players: Record<string, PlayerTrack>
}

export interface PlayerMetrics {
  name: string
  tracked_time_s: number
  distance_m: number
  distance_unsmoothed_m: number
  distance_per_min_m: number
  speed_m_s: { mean: number; median: number; p95: number; max: number }
  share_outside_court: number
  coverage: {
    zones: Record<string, number>
    depth: Record<'front' | 'mid' | 'rear', number>
    side: Record<'left' | 'centre' | 'right', number>
  }
}

export interface Metrics {
  players: Record<string, PlayerMetrics>
  assumptions: string[]
}

// ---- analysis.json (pipeline.analysis) ----

export const CORNERS = ['front-left', 'front-right', 'mid-left', 'mid-right', 'rear-left', 'rear-right'] as const
export type Corner = (typeof CORNERS)[number]

export interface OwnHalfPoint { lat: number; depth: number }

export interface CornerStats {
  count: number
  share: number
  median_out_s: number | null
  median_distance_m: number | null
  recovered_share: number | null
  median_recovery_s: number | null
  target: OwnHalfPoint | null
}

export interface RecoveryStats {
  movements: number
  with_known_outcome: number
  recovered_share: number | null
  median_s: number | null
  p75_s: number | null
}

export interface SpeedStats { mean: number | null; p95: number | null }

export interface Rally {
  id: number
  start: number
  end: number
  duration_s: number
  period: number
  partial_start: boolean
  partial_end: boolean
  players: Record<string, { distance_m: number; mean_speed: number | null; movements: number }>
}

export interface Period {
  id: number
  start: number
  end: number
  near: string
  rallies: number
  players: Record<string, {
    base: OwnHalfPoint & { x: number; y: number }
    speed: SpeedStats
    recovery: RecoveryStats
    corners: Record<Corner, CornerStats>
    halves: { half: number; rallies: number; speed: SpeedStats; recovery: RecoveryStats }[]
  }>
}

export interface Analysis {
  fps: number
  players: Record<string, {
    name: string
    colour: string
    base: OwnHalfPoint
    corners: Record<Corner, CornerStats>
    recovery: RecoveryStats
    /** shares and base averaged over both ends (see the end-bias note in assumptions) */
    end_balanced?: boolean
  }>
  rallies: Rally[]
  periods: Period[]
  assumptions: string[]
}

/** The period (ends configuration) in force at a frame: the last one that started at or before it. */
export function periodAt(a: Analysis, frame: number): Period | null {
  let current: Period | null = a.periods[0] ?? null
  for (const p of a.periods) if (p.start <= frame) current = p
  return current
}

/** Index of the rally containing the frame, or -1. */
export function rallyIndexAt(a: Analysis, frame: number): number {
  let lo = 0
  let hi = a.rallies.length - 1
  while (lo <= hi) {
    const mid = (lo + hi) >> 1
    const r = a.rallies[mid]
    if (frame < r.start) hi = mid - 1
    else if (frame > r.end) lo = mid + 1
    else return mid
  }
  return -1
}

/** Own-half point -> court coordinates for a player at the near (camera) or far end. */
export function ownHalfToCourt(p: OwnHalfPoint, near: boolean): { x: number; y: number } {
  return near ? { x: p.lat, y: -p.depth } : { x: -p.lat, y: p.depth }
}

export interface PreparedPlayer {
  key: string
  name: string
  colour: string
  frames: Int32Array
  x: Float32Array
  y: Float32Array
  run: Int32Array
  /** video frame -> index into the arrays, or -1 when the player has no position */
  indexOfFrame: Int32Array
  /** distance counted up to each index (same rules as metrics.json: runs >= min_run_s) */
  cumDist: Float32Array
}

// ---- public uploads (app/uploads.py) ----

export interface AppConfig {
  public: boolean
  max_duration_s: number
  max_upload_mb: number
  retention_days: number
  uploads_per_day: number
}

export type UploadState = 'uploaded' | 'preparing' | 'needs_corners' | 'queued' | 'processing' | 'done' | 'failed'

export interface QualityCheck {
  name: string
  value: number
  level: 'ok' | 'warn' | 'fail'
  detail: string
}

export interface UploadStatus {
  id: string
  state: UploadState
  step: string | null
  progress: number | null
  error: string | null
  checks: QualityCheck[] | null
  video: { width: number; height: number; fps: number; frame_count: number; duration_s: number } | null
  corners: [number, number][] | null
  title: string | null
  names: Partial<Record<'P1' | 'P2', string>> | null
  original_name: string | null
  created_at: string | null
  expires_at: string | null
  elapsed_s: number | null
  queue_position: number | null
  can_retry: boolean
}

type NoteInput = { body: string; timestamp_s: number | null; player: 'P1' | 'P2' | null }
type NoteChanges = { body?: string; timestamp_s?: number | null; player?: 'P1' | 'P2' | null }

/** Where a list of notes lives: a saved match or a public upload. */
export interface NoteStore {
  key: string
  list: () => Promise<Note[]>
  create: (note: NoteInput) => Promise<Note>
  update: (id: number, changes: NoteChanges) => Promise<Note>
  remove: (id: number) => Promise<void>
}

async function request<T>(url: string, method = 'GET', body?: unknown): Promise<T> {
  const res = await fetch(url, {
    method,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!res.ok) {
    // FastAPI puts the reason in "detail" (a string, or a list of validation errors).
    let detail = res.statusText
    try {
      const j = await res.json()
      detail = typeof j.detail === 'string' ? j.detail : j.detail?.[0]?.msg ?? detail
    } catch { /* not JSON */ }
    throw new Error(detail)
  }
  return (res.status === 204 ? undefined : await res.json()) as T
}

const enc = encodeURIComponent

export const api = {
  runs: () => request<RunSummary[]>('/api/runs'),
  movement: (id: string) => request<Movement>(`/api/runs/${enc(id)}/movement`),
  metrics: (id: string) => request<Metrics>(`/api/runs/${enc(id)}/metrics`),
  videoUrl: (id: string) => `/api/runs/${enc(id)}/video`,
  /** null when the run has not been analysed yet */
  analysis: (id: string) => request<Analysis>(`/api/runs/${enc(id)}/analysis`).catch(() => null),

  matches: () => request<Match[]>('/api/matches'),
  createMatch: (run_id: string, name: string, match_date: string | null) =>
    request<Match>('/api/matches', 'POST', { run_id, name, match_date }),
  updateMatch: (id: number, changes: { name?: string; match_date?: string | null }) =>
    request<Match>(`/api/matches/${id}`, 'PATCH', changes),
  deleteMatch: (id: number) => request<void>(`/api/matches/${id}`, 'DELETE'),

  matchNotes: (matchId: number): NoteStore => ({
    key: `match-${matchId}`,
    list: () => request<Note[]>(`/api/matches/${matchId}/notes`),
    create: (note) => request<Note>(`/api/matches/${matchId}/notes`, 'POST', note),
    update: (id, changes) => request<Note>(`/api/notes/${id}`, 'PATCH', changes),
    remove: (id) => request<void>(`/api/notes/${id}`, 'DELETE'),
  }),

  config: () => request<AppConfig>('/api/config'),
  upload: (id: string) => request<UploadStatus>(`/api/uploads/${enc(id)}`),
  updateUpload: (id: string, changes: { title?: string | null; names?: Partial<Record<'P1' | 'P2', string>> }) =>
    request<UploadStatus>(`/api/uploads/${enc(id)}`, 'PATCH', changes),
  setCorners: (id: string, corners: [number, number][]) =>
    request<UploadStatus>(`/api/uploads/${enc(id)}/corners`, 'POST', { corners }),
  uploadMovement: (id: string) => request<Movement>(`/api/uploads/${enc(id)}/movement`),
  uploadMetrics: (id: string) => request<Metrics>(`/api/uploads/${enc(id)}/metrics`),
  uploadAnalysis: (id: string) => request<Analysis>(`/api/uploads/${enc(id)}/analysis`).catch(() => null),
  uploadVideoUrl: (id: string) => `/api/uploads/${enc(id)}/video`,
  courtImageUrl: (id: string) => `/api/uploads/${enc(id)}/court.png`,
  uploadNotes: (id: string): NoteStore => ({
    key: `upload-${id}`,
    list: () => request<Note[]>(`/api/uploads/${enc(id)}/notes`),
    create: (note) => request<Note>(`/api/uploads/${enc(id)}/notes`, 'POST', note),
    update: (nid, changes) => request<Note>(`/api/uploads/${enc(id)}/notes/${nid}`, 'PATCH', changes),
    remove: (nid) => request<void>(`/api/uploads/${enc(id)}/notes/${nid}`, 'DELETE'),
  }),
}

/** Send a video as the raw request body, reporting upload progress (fetch cannot). */
export function sendVideo(file: File, onProgress: (fraction: number) => void): { done: Promise<UploadStatus>; abort: () => void } {
  const xhr = new XMLHttpRequest()
  const done = new Promise<UploadStatus>((resolve, reject) => {
    xhr.open('POST', '/api/uploads')
    xhr.setRequestHeader('Content-Type', 'application/octet-stream')
    xhr.setRequestHeader('X-Filename', file.name.replace(/[^\x20-\x7e]/g, '_'))
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(e.loaded / e.total) }
    xhr.onload = () => {
      let body: { detail?: unknown } & Partial<UploadStatus> = {}
      try { body = JSON.parse(xhr.responseText) } catch { /* not JSON */ }
      if (xhr.status >= 200 && xhr.status < 300) resolve(body as UploadStatus)
      else reject(new Error(typeof body.detail === 'string' ? body.detail : `Upload failed (${xhr.status})`))
    }
    xhr.onerror = () => reject(new Error('The upload was interrupted. Check your connection and try again.'))
    xhr.onabort = () => reject(new Error('Upload cancelled.'))
    xhr.send(file)
  })
  return { done, abort: () => xhr.abort() }
}

/** Copies of the data with the player names the uploader typed in (instead of P1/P2). */
export function withNames<T extends { players: Record<string, { name: string }> }>(
  data: T, names: Partial<Record<string, string>> | null | undefined,
): T {
  if (!names) return data
  const players = Object.fromEntries(Object.entries(data.players).map(([k, p]) => [k, names[k] ? { ...p, name: names[k]! } : p]))
  return { ...data, players }
}

export function preparePlayers(m: Movement): PreparedPlayer[] {
  const minRunFrames = Math.round(m.min_run_s * m.fps)
  return Object.entries(m.players).map(([key, p]) => {
    const n = p.frames.length
    const frames = Int32Array.from(p.frames)
    const x = Float32Array.from(p.x)
    const y = Float32Array.from(p.y)
    const run = Int32Array.from(p.run)
    const indexOfFrame = new Int32Array(m.frame_count).fill(-1)
    for (let i = 0; i < n; i++) if (frames[i] < m.frame_count) indexOfFrame[frames[i]] = i

    const runLength = new Map<number, number>()
    for (let i = 0; i < n; i++) runLength.set(run[i], (runLength.get(run[i]) ?? 0) + 1)
    const cumDist = new Float32Array(n)
    for (let i = 1; i < n; i++) {
      const counted = run[i] === run[i - 1] && (runLength.get(run[i]) ?? 0) >= minRunFrames
      cumDist[i] = cumDist[i - 1] + (counted ? Math.hypot(x[i] - x[i - 1], y[i] - y[i - 1]) : 0)
    }
    return { key, name: p.name, colour: p.chart_colour, frames, x, y, run, indexOfFrame, cumDist }
  })
}

/** Speed in m/s around index i, over +-3 frames within the same run. */
export function speedAt(p: PreparedPlayer, i: number, fps: number): number | null {
  const a = Math.max(0, i - 3)
  const b = Math.min(p.frames.length - 1, i + 3)
  let lo = a
  let hi = b
  while (lo < i && p.run[lo] !== p.run[i]) lo++
  while (hi > i && p.run[hi] !== p.run[i]) hi--
  if (hi === lo) return null
  const dt = (p.frames[hi] - p.frames[lo]) / fps
  return Math.hypot(p.x[hi] - p.x[lo], p.y[hi] - p.y[lo]) / dt
}

const HALF_L = 6.7
const SINGLES_HALF_W = 2.59

/** Zone in the player's own half, from their view facing the net (matches metrics.py). */
export function zoneAt(x: number, y: number): string {
  const lateral = y > 0 ? -x : x
  const depth = Math.abs(y)
  const third = HALF_L / 3
  const d = depth < third ? 'front' : depth < 2 * third ? 'mid' : 'rear'
  const c = (2 * SINGLES_HALF_W) / 6
  const s = lateral < -c ? 'left' : lateral > c ? 'right' : 'centre'
  return `${d} ${s}`
}

export function inSegment(frame: number, segments: [number, number][]): boolean {
  return segments.some(([a, b]) => frame >= a && frame <= b)
}

export function formatTime(s: number): string {
  const m = Math.floor(s / 60)
  const sec = Math.floor(s % 60)
  return `${m}:${sec.toString().padStart(2, '0')}`
}
