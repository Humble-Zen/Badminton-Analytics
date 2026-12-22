import type { Metrics, PreparedPlayer } from '../data'
import { speedAt, zoneAt } from '../data'

interface Props {
  players: PreparedPlayer[]
  metrics: Metrics | null
  frame: number
  fps: number
  visible: Record<string, boolean>
  onToggle: (key: string) => void
  focus: string | null
  onFocus: (key: string | null) => void
}

const pct = (v: number) => `${Math.round(v * 100)}%`

export function PlayersPanel({ players, metrics, frame, fps, visible, onToggle, focus, onFocus }: Props) {
  const f = Math.floor(frame)
  return (
    <div className="players-panel">
      {players.map((p) => {
        const idx = f < p.indexOfFrame.length ? p.indexOfFrame[f] : -1
        // Distance so far: up to the last known position at or before this frame.
        let last = idx
        if (last < 0) {
          let lo = 0
          let hi = p.frames.length - 1
          last = -1
          while (lo <= hi) {
            const mid = (lo + hi) >> 1
            if (p.frames[mid] <= f) {
              last = mid
              lo = mid + 1
            } else hi = mid - 1
          }
        }
        const soFar = last >= 0 ? p.cumDist[last] : 0
        const speed = idx >= 0 ? speedAt(p, idx, fps) : null
        const m = metrics?.players[p.key]
        return (
          <section key={p.key} className={`player-card${focus && focus !== p.key ? ' dimmed' : ''}`}>
            <header>
              <span className="swatch" style={{ background: p.colour }} aria-hidden />
              <h2>{p.name}</h2>
              <span className="player-key">{p.key}</span>
            </header>
            <div className="card-actions">
              <label className="toggle">
                <input type="checkbox" checked={visible[p.key] !== false} onChange={() => onToggle(p.key)} />
                Show
              </label>
              <button className={focus === p.key ? 'active' : ''}
                onClick={() => onFocus(focus === p.key ? null : p.key)}>
                {focus === p.key ? 'Unfocus' : 'Focus'}
              </button>
            </div>
            <dl className="live">
              <div><dt>Distance so far</dt><dd>{Math.round(soFar)} m</dd></div>
              <div><dt>Speed now</dt><dd>{speed === null ? '–' : `${speed.toFixed(1)} m/s`}</dd></div>
              <div><dt>Court zone</dt><dd>{idx >= 0 ? zoneAt(p.x[idx], p.y[idx]) : 'not tracked'}</dd></div>
            </dl>
            {m && (
              <dl className="summary">
                <div><dt>Match distance</dt><dd>~{Math.round(m.distance_m)} m</dd></div>
                <div><dt>Tracked time</dt><dd>{(m.tracked_time_s / 60).toFixed(1)} min</dd></div>
                <div><dt>Speed median / p95</dt><dd>{m.speed_m_s.median} / {m.speed_m_s.p95} m/s</dd></div>
                <div><dt>Front / mid / rear</dt>
                  <dd>{pct(m.coverage.depth.front)} / {pct(m.coverage.depth.mid)} / {pct(m.coverage.depth.rear)}</dd></div>
                <div><dt>Left / centre / right</dt>
                  <dd>{pct(m.coverage.side.left)} / {pct(m.coverage.side.centre)} / {pct(m.coverage.side.right)}</dd></div>
              </dl>
            )}
          </section>
        )
      })}
      <details className="caveats">
        <summary>About these numbers</summary>
        <p>Positions are estimated from a single fixed camera: the player's foot point is mapped onto the
          court floor. The 3D view shows those floor positions, not a reconstruction of the player's body.
          Distances and speeds are estimates that have not been validated. Compare them between players and
          matches rather than reading them as exact.</p>
        {metrics && <ul>{metrics.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>}
      </details>
    </div>
  )
}
