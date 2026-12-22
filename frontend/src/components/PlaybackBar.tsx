import type { Overlays, ViewPreset } from '../court/CourtScene'
import { formatTime } from '../data'

export const TRAIL_OPTIONS = [
  { label: 'Off', seconds: 0 },
  { label: '2 s', seconds: 2 },
  { label: '5 s', seconds: 5 },
  { label: '10 s', seconds: 10 },
  { label: '30 s', seconds: 30 },
]
const SPEEDS = [0.25, 0.5, 1, 2, 4]
const VIEWS: { id: ViewPreset; label: string }[] = [
  { id: 'broadcast', label: 'Camera' },
  { id: 'top', label: 'Top' },
  { id: 'side', label: 'Side' },
  { id: 'far', label: 'Far end' },
]

interface Props {
  frame: number
  totalFrames: number
  fps: number
  segments: [number, number][]
  playing: boolean
  onPlayPause: () => void
  onSeek: (frame: number) => void
  speed: number
  onSpeed: (s: number) => void
  trailSeconds: number
  onTrail: (s: number) => void
  onView: (v: ViewPreset) => void
  videoOn: boolean
  onVideo: (on: boolean) => void
  rallies: { id: number; start: number; end: number }[]
  currentRally: number | null
  overlays: Overlays
  onOverlays: (o: Overlays) => void
  hasAnalysis: boolean
}

export function PlaybackBar(p: Props) {
  const total = Math.max(1, p.totalFrames - 1)
  return (
    <div className="playback">
      <div className="seek-row">
        <button className="play" onClick={p.onPlayPause} aria-label={p.playing ? 'Pause' : 'Play'}
          title="Play/pause (Space)">
          {p.playing ? '❚❚' : '▶'}
        </button>
        <span className="time">{formatTime(p.frame / p.fps)} / {formatTime(p.totalFrames / p.fps)}</span>
        <div className="seek">
          <div className="seek-track" aria-hidden>
            {p.segments.map(([a, b]) => (
              <div key={a} className="seek-segment"
                style={{ left: `${(a / total) * 100}%`, width: `${((b - a) / total) * 100}%` }} />
            ))}
          </div>
          <div className="seek-rallies" aria-hidden>
            {p.rallies.map((r) => (
              <div key={r.id} className={r.id === p.currentRally ? 'seek-rally current' : 'seek-rally'}
                style={{ left: `${(r.start / total) * 100}%`, width: `${((r.end - r.start) / total) * 100}%` }} />
            ))}
          </div>
          <input type="range" min={0} max={total} step={1} value={Math.floor(p.frame)}
            onChange={(e) => p.onSeek(Number(e.target.value))} aria-label="Seek"
            title="Seek (←/→ 5 s, ,/. one frame). Shaded = tracked main-camera footage; marks above = rallies" />
        </div>
      </div>
      <div className="options-row">
        <label>Speed
          <select value={p.speed} onChange={(e) => p.onSpeed(Number(e.target.value))}>
            {SPEEDS.map((s) => <option key={s} value={s}>{s}×</option>)}
          </select>
        </label>
        <label>Trail
          <select value={p.trailSeconds} onChange={(e) => p.onTrail(Number(e.target.value))}>
            {TRAIL_OPTIONS.map((t) => <option key={t.seconds} value={t.seconds}>{t.label}</option>)}
          </select>
        </label>
        <div className="view-buttons" role="group" aria-label="Camera view">
          <span>View</span>
          {VIEWS.map((v) => <button key={v.id} onClick={() => p.onView(v.id)}>{v.label}</button>)}
        </div>
        <div className="overlay-toggles" role="group" aria-label="Analysis overlays"
          title={p.hasAnalysis ? 'Drawn for the current period (set of ends). Near/far end positions carry a camera-angle bias: see Analysis > How these are measured' : 'Run the analysis step to enable'}>
          <span>Overlays</span>
          {(['heatmap', 'base', 'footwork'] as const).map((k) => (
            <label key={k} className="toggle">
              <input type="checkbox" checked={p.overlays[k]} disabled={!p.hasAnalysis}
                onChange={(e) => p.onOverlays({ ...p.overlays, [k]: e.target.checked })} />
              {k === 'heatmap' ? 'Heatmap' : k === 'base' ? 'Base' : 'Footwork'}
            </label>
          ))}
        </div>
        <label className="toggle">
          <input type="checkbox" checked={p.videoOn} onChange={(e) => p.onVideo(e.target.checked)} />
          Show video
        </label>
      </div>
    </div>
  )
}
