import { useEffect, useMemo, useRef, useState } from 'react'
import type { CSSProperties } from 'react'
import { formatTime, periodAt, rallyIndexAt } from '../data'
import type { Analysis, Corner, CornerStats, Period, Rally, RecoveryStats } from '../data'

interface Props {
  analysis: Analysis | null
  frame: number
  fps: number
  onSeekFrame: (frame: number) => void
}

const pct = (v: number | null | undefined) => (v === null || v === undefined ? '–' : `${Math.round(v * 100)}%`)
const sec = (v: number | null | undefined) => (v === null || v === undefined ? '–' : `${v.toFixed(2)} s`)
const num = (v: number | null | undefined) => (v === null || v === undefined ? '–' : v.toFixed(2))

export function AnalysisPanel({ analysis, frame, fps, onSeekFrame }: Props) {
  const [order, setOrder] = useState<'time' | 'longest'>('time')
  const tableRef = useRef<HTMLDivElement>(null)
  const rallies = useMemo(() => {
    if (!analysis) return []
    const list = [...analysis.rallies]
    if (order === 'longest') list.sort((a, b) => b.duration_s - a.duration_s)
    return list
  }, [analysis, order])

  if (!analysis) {
    return (
      <p className="hint">No analysis for this match yet. Run <code>python -m pipeline.analysis</code> on its
        run folder (see the README).</p>
    )
  }

  const f = Math.floor(frame)
  const ri = rallyIndexAt(analysis, f)
  const current = ri >= 0 ? analysis.rallies[ri] : null
  const period = periodAt(analysis, f)
  const next = analysis.rallies.find((r) => r.start > f)
  const prev = [...analysis.rallies].reverse().find((r) => r.start < (current ? current.start : f))
  const durations = analysis.rallies.map((r) => r.duration_s).sort((a, b) => a - b)
  const median = durations.length ? durations[Math.floor(durations.length / 2)] : 0
  const keys = Object.keys(analysis.players)

  return (
    <AnalysisBody analysis={analysis} rallies={rallies} order={order} setOrder={setOrder} current={current}
      period={period} prev={prev} next={next} median={median} durations={durations} keys={keys} f={f} fps={fps}
      onSeekFrame={onSeekFrame} tableRef={tableRef} />
  )
}

interface BodyProps {
  analysis: Analysis
  rallies: Rally[]
  order: 'time' | 'longest'
  setOrder: (o: 'time' | 'longest') => void
  current: Rally | null
  period: Period | null
  prev: Rally | undefined
  next: Rally | undefined
  median: number
  durations: number[]
  keys: string[]
  f: number
  fps: number
  onSeekFrame: (frame: number) => void
  tableRef: React.RefObject<HTMLDivElement | null>
}

function AnalysisBody({ analysis, rallies, order, setOrder, current, period, prev, next, median, durations, keys, f,
  fps, onSeekFrame, tableRef }: BodyProps) {
  // Keep the current rally visible in the list while the replay plays.
  useEffect(() => {
    const wrap = tableRef.current
    const row = wrap?.querySelector<HTMLTableRowElement>('tr.active')
    if (!wrap || !row) return
    const top = row.offsetTop - 28
    if (top < wrap.scrollTop || top + row.offsetHeight > wrap.scrollTop + wrap.clientHeight - 28) wrap.scrollTop = top
  }, [current?.id, order, tableRef])

  return (
    <div className="analysis-panel">
      <section className="now">
        <div className="row spread">
          <strong>
            {current ? `Rally ${current.id} of ${analysis.rallies.length}` : 'Between rallies'}
          </strong>
          <span className="hint">
            {current ? `${formatTime((f - current.start) / fps)} in` : period ? `Period ${period.id}` : ''}
          </span>
        </div>
        <div className="row">
          <button disabled={!prev} onClick={() => prev && onSeekFrame(prev.start)}>◀ Previous rally</button>
          <button disabled={!next} onClick={() => next && onSeekFrame(next.start)}>Next rally ▶</button>
        </div>
      </section>

      <section>
        <div className="row spread">
          <h3>Rallies</h3>
          <select value={order} onChange={(e) => setOrder(e.target.value as 'time' | 'longest')} aria-label="Sort rallies">
            <option value="time">In order</option>
            <option value="longest">Longest first</option>
          </select>
        </div>
        <p className="hint">
          {analysis.rallies.length} rallies · median {median.toFixed(1)} s · longest {durations.at(-1)?.toFixed(1)} s
        </p>
        <div className="rally-table-wrap" ref={tableRef}>
          <table className="rally-table">
            <thead>
              <tr>
                <th>#</th><th>Start</th><th>Length</th>
                {keys.map((k) => <th key={k} title={`${analysis.players[k].name}: distance in rally`}>{shortName(analysis.players[k].name)}</th>)}
              </tr>
            </thead>
            <tbody>
              {rallies.map((r) => (
                <RallyRow key={r.id} rally={r} keys={keys} fps={fps} active={current?.id === r.id} onSeek={onSeekFrame} />
              ))}
            </tbody>
          </table>
        </div>
        <p className="hint">~ = the edit cut part of this rally.</p>
      </section>

      {keys.map((k) => (
        <PlayerAnalysis key={k} name={analysis.players[k].name} colour={analysis.players[k].colour}
          base={analysis.players[k].base} recovery={analysis.players[k].recovery}
          corners={analysis.players[k].corners} balanced={analysis.players[k].end_balanced} />
      ))}

      <Fatigue periods={analysis.periods} names={Object.fromEntries(keys.map((k) => [k, analysis.players[k].name]))} />

      <details className="caveats">
        <summary>How these are measured</summary>
        <ul>{analysis.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>
      </details>
    </div>
  )
}

function shortName(name: string): string {
  const parts = name.split(' ')
  return parts.length > 1 ? parts[parts.length - 1] : name
}

function RallyRow({ rally, keys, fps, active, onSeek }: {
  rally: Rally; keys: string[]; fps: number; active: boolean; onSeek: (f: number) => void
}) {
  const partial = rally.partial_start || rally.partial_end
  return (
    <tr className={active ? 'active' : ''} onClick={() => onSeek(rally.start)} tabIndex={0}
      onKeyDown={(e) => { if (e.key === 'Enter') onSeek(rally.start) }} title="Jump to this rally">
      <td>{rally.id}</td>
      <td>{formatTime(rally.start / fps)}</td>
      <td>{partial ? '~' : ''}{rally.duration_s.toFixed(1)} s</td>
      {keys.map((k) => <td key={k}>{Math.round(rally.players[k]?.distance_m ?? 0)} m</td>)}
    </tr>
  )
}

const GRID: { row: string; cells: Corner[] }[] = [
  { row: 'Front', cells: ['front-left', 'front-right'] },
  { row: 'Mid', cells: ['mid-left', 'mid-right'] },
  { row: 'Rear', cells: ['rear-left', 'rear-right'] },
]

function PlayerAnalysis({ name, colour, base, recovery, corners, balanced }: {
  name: string; colour: string; base: { lat: number; depth: number }; recovery: RecoveryStats
  corners: Record<Corner, CornerStats>; balanced?: boolean
}) {
  const maxShare = Math.max(...Object.values(corners).map((c) => c.share), 0.01)
  const side = Math.abs(base.lat) < 0.1 ? 'on the centre line'
    : `${Math.abs(base.lat).toFixed(1)} m ${base.lat < 0 ? 'left' : 'right'} of centre`
  return (
    <section className="player-card">
      <header>
        <span className="swatch" style={{ background: colour }} aria-hidden />
        <h2>{name}</h2>
      </header>
      <dl className="live">
        <div><dt>Base</dt><dd>{base.depth.toFixed(1)} m from net, {side}</dd></div>
        <div><dt>Movements from base</dt><dd>{recovery.movements}</dd></div>
        <div><dt>Back at base before next move</dt><dd>{pct(recovery.recovered_share)}</dd></div>
        <div><dt>Recovery time median / p75</dt><dd>{sec(recovery.median_s)} / {sec(recovery.p75_s)}</dd></div>
      </dl>
      <div className="footwork">
        <div className="footwork-caption"><span>net</span></div>
        {GRID.map(({ row, cells }) => (
          <div className="footwork-row" key={row}>
            <span className="footwork-label">{row}</span>
            {cells.map((c) => {
              const s = corners[c]
              const style = { '--fill': colour, '--alpha': (0.15 + 0.75 * (s.share / maxShare)).toFixed(2) } as CSSProperties
              return (
                <div key={c} className="footwork-cell" style={style}
                  title={`${c}: ${s.count} movements` +
                    (s.median_out_s !== null ? `\nmedian ${s.median_out_s} s to get there` : '') +
                    (s.median_recovery_s !== null ? `\nmedian ${s.median_recovery_s} s back to base` : '') +
                    (s.recovered_share !== null ? `\nback at base ${Math.round(s.recovered_share * 100)}% of the time` : '')}>
                  <strong>{pct(s.share)}</strong>
                  <span>{s.count} · {s.median_out_s !== null ? `${s.median_out_s.toFixed(1)} s` : '–'}</span>
                </div>
              )
            })}
          </div>
        ))}
        <div className="footwork-caption spread"><span>player's left</span><span>baseline</span><span>player's right</span></div>
        <p className="hint">Share of movements to each corner · count · median time to get there.
          {balanced ? ' Shares and base are averaged over both ends of the court to cancel the camera-angle bias.' : ''}</p>
      </div>
    </section>
  )
}

function Fatigue({ periods, names }: { periods: Period[]; names: Record<string, string> }) {
  const keys = Object.keys(names)
  return (
    <section>
      <h3>Through the match</h3>
      <p className="hint">Each period is one set of ends (players change ends between games). Compare the first
        and second half <em>within</em> a period to see whether speed drops or recovery slows. Between periods the
        players are at different ends, which shifts the measurements (see “How these are measured”).</p>
      <table className="fatigue-table">
        <thead>
          <tr>
            <th></th>
            {keys.map((k) => <th key={k} colSpan={2}>{shortName(names[k])}</th>)}
          </tr>
          <tr>
            <th></th>
            {keys.map((k) => [<th key={`${k}s`} title="Mean movement speed during rallies">m/s</th>,
              <th key={`${k}r`} title="Median time back to base">Rec. s</th>])}
          </tr>
        </thead>
        <tbody>
          {periods.map((p) => [
            <tr key={`p${p.id}`} className="period-row">
              <td title={`${p.rallies} rallies`}>Period {p.id}</td>
              {keys.map((k) => [
                <td key={`${k}s`}>{num(p.players[k]?.speed.mean)}</td>,
                <td key={`${k}r`}>{num(p.players[k]?.recovery.median_s)}</td>,
              ])}
            </tr>,
            ...(p.players[keys[0]]?.halves ?? []).map((h, hi) => (
              <tr key={`p${p.id}h${h.half}`}>
                <td className="indent">{hi === 0 ? '1st half' : '2nd half'}</td>
                {keys.map((k) => {
                  const ph = p.players[k]?.halves[hi]
                  return [<td key={`${k}s`}>{num(ph?.speed.mean)}</td>, <td key={`${k}r`}>{num(ph?.recovery.median_s)}</td>]
                })}
              </tr>
            )),
          ])}
        </tbody>
      </table>
      <p className="hint">m/s = mean movement speed during rallies. Rec. s = median seconds back to base after a
        movement. Periods: {periods.map((p) => `${p.id} = ${p.rallies} rallies`).join(', ')}.</p>
    </section>
  )
}
