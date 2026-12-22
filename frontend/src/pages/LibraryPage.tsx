import { useCallback, useEffect, useState } from 'react'
import { NotesPanel } from '../components/NotesPanel'
import { LazyWorkspace } from '../components/LazyWorkspace'
import type { Tab } from '../components/Workspace'
import { api } from '../data'
import type { Analysis, Match, Metrics, Movement, RunSummary } from '../data'
import { Link } from '../router'

/** The local match library: matches processed on this computer, saved matches and coach notes. */
export function LibraryPage() {
  const [runs, setRuns] = useState<RunSummary[]>([])
  const [matches, setMatches] = useState<Match[]>([])
  const [runId, setRunId] = useState<string>('')
  const [movement, setMovement] = useState<Movement | null>(null)
  const [metrics, setMetrics] = useState<Metrics | null>(null)
  const [analysis, setAnalysis] = useState<Analysis | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [tab, setTab] = useState<Tab>('players')

  // Saved matches and processed runs; the selection is a run id (one match per run).
  const refreshLists = useCallback(async () => {
    try {
      const [r, m] = await Promise.all([api.runs(), api.matches()])
      setRuns(r)
      setMatches(m)
      setRunId((cur) => cur || m.find((x) => x.run_available)?.run_id || r[0]?.id || '')
    } catch (e) {
      setError(`Could not reach the API (${(e as Error).message}). Is the backend running?`)
    }
  }, [])
  useEffect(() => { void refreshLists() }, [refreshLists])

  useEffect(() => {
    if (!runId) return
    setMovement(null)
    setMetrics(null)
    setAnalysis(null)
    Promise.all([api.movement(runId), api.metrics(runId), api.analysis(runId)])
      .then(([m, s, a]) => {
        setMovement(m)
        setMetrics(s)
        setAnalysis(a)
        setError(null)
      })
      .catch((e: Error) => setError(`Could not load ${runId}: ${e.message}`))
  }, [runId])

  const run = runs.find((r) => r.id === runId) ?? null
  const match = matches.find((m) => m.run_id === runId) ?? null
  const unsavedRuns = runs.filter((r) => r.match_id === null)

  return (
    <div className="app">
      <header className="topbar">
        <h1><Link to="/" className="home-link">Badminton Movement Analytics</Link></h1>
        <label>Match
          <select value={runId} onChange={(e) => setRunId(e.target.value)} disabled={!runs.length && !matches.length}>
            {matches.length > 0 && (
              <optgroup label="Saved matches">
                {matches.map((m) => (
                  <option key={m.id} value={m.run_id} disabled={!m.run_available}>
                    {m.name}{m.match_date ? ` · ${m.match_date}` : ''}{m.run_available ? '' : ' (data missing)'}
                  </option>
                ))}
              </optgroup>
            )}
            {unsavedRuns.length > 0 && (
              <optgroup label="Processed, not saved yet">
                {unsavedRuns.map((r) => (
                  <option key={r.id} value={r.id}>{Object.values(r.players).join(' vs ') || r.id} ({r.id})</option>
                ))}
              </optgroup>
            )}
          </select>
        </label>
        {run && !match && (
          <button className="primary" onClick={() => setTab('notes')}>Save match…</button>
        )}
        <span className="spacer" />
        <Link to="/" className="button-link">Upload a video</Link>
      </header>

      {error && <div className="error" role="alert">{error}</div>}

      <LazyWorkspace movement={movement} metrics={metrics} analysis={analysis} loading={!error}
        videoUrl={runId ? api.videoUrl(runId) : null} tab={tab} onTab={setTab}
        notesLabel={`Notes${match ? ` (${match.note_count})` : ''}`}
        renderNotes={({ currentTime, playerNames, seekTime }) => run ? (
          <NotesPanel run={run} match={match} currentTime={currentTime} playerNames={playerNames}
            onSeekTime={seekTime} onMatchChanged={() => void refreshLists()} />
        ) : null} />
    </div>
  )
}
