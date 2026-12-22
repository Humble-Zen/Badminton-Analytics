import { useCallback, useEffect, useMemo, useState } from 'react'
import type { FormEvent } from 'react'
import { CornerPicker } from '../components/CornerPicker'
import { Notes } from '../components/NotesPanel'
import { LazyWorkspace } from '../components/LazyWorkspace'
import type { Tab } from '../components/Workspace'
import { api, withNames } from '../data'
import type { Analysis, Metrics, Movement, QualityCheck, UploadStatus } from '../data'
import type { Pt } from '../courtModel'
import { forgetUpload } from '../recent'
import { Link } from '../router'

const ACTIVE = new Set(['uploaded', 'preparing', 'queued', 'processing'])

function formatDate(iso: string | null): string {
  if (!iso) return ''
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString(undefined, { dateStyle: 'medium' })
}

function CopyLink() {
  const [copied, setCopied] = useState(false)
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(window.location.href)
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    } catch {
      window.prompt('Copy this link:', window.location.href)
    }
  }
  return <button onClick={() => void copy()}>{copied ? 'Link copied' : 'Copy link'}</button>
}

function Checks({ checks }: { checks: QualityCheck[] }) {
  const icon = { ok: '✓', warn: '!', fail: '✕' }
  return (
    <ul className="checks">
      {checks.map((c) => (
        <li key={c.name} className={`check ${c.level}`}>
          <span className="check-icon" aria-label={c.level}>{icon[c.level]}</span>
          <div>
            <strong>{c.name}</strong> <span className="check-value">{c.value}</span>
            <p className="hint">{c.detail}</p>
          </div>
        </li>
      ))}
    </ul>
  )
}

/** Rough wait shown while processing: CPU hosting takes about 1.2-3x the video length. */
function estimate(status: UploadStatus): string | null {
  const d = status.video?.duration_s
  if (!d) return null
  const lo = Math.max(1, Math.round((d * 1.2) / 60))
  const hi = Math.max(lo + 1, Math.round((d * 3) / 60))
  return `An analysis usually takes ${lo}–${hi} minutes for a video this long.`
}

export function UploadPage({ id }: { id: string }) {
  const [status, setStatus] = useState<UploadStatus | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [cornerError, setCornerError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [retrying, setRetrying] = useState(false)
  const [data, setData] = useState<{ movement: Movement; metrics: Metrics; analysis: Analysis | null } | null>(null)
  const [tab, setTab] = useState<Tab>('players')

  const refresh = useCallback(async () => {
    try {
      setStatus(await api.upload(id))
      setLoadError(null)
    } catch (e) {
      const msg = (e as Error).message
      setLoadError(msg)
      if (/No such upload/.test(msg)) forgetUpload(id)
    }
  }, [id])
  useEffect(() => { void refresh() }, [refresh])

  // Poll while something is happening on the server.
  useEffect(() => {
    if (!status || !ACTIVE.has(status.state)) return
    const t = setTimeout(() => void refresh(), status.state === 'processing' ? 3000 : 2000)
    return () => clearTimeout(t)
  }, [status, refresh])

  const done = status?.state === 'done'
  useEffect(() => {
    if (!done) return
    Promise.all([api.uploadMovement(id), api.uploadMetrics(id), api.uploadAnalysis(id)])
      .then(([movement, metrics, analysis]) => setData({ movement, metrics, analysis }))
      .catch((e: Error) => setLoadError(`Could not load the results: ${e.message}`))
  }, [done, id])

  const title = status?.title || status?.original_name || 'Your analysis'
  useEffect(() => { document.title = `${title} · Badminton Movement Analytics` }, [title])

  const names = status?.names
  const named = useMemo(() => data && {
    movement: withNames(data.movement, names),
    metrics: withNames(data.metrics, names),
    analysis: data.analysis && withNames(data.analysis, names),
  }, [data, names])

  const submitCorners = async (corners: Pt[]) => {
    setBusy(true)
    setCornerError(null)
    try {
      setStatus(await api.setCorners(id, corners))
      setRetrying(false)
    } catch (e) {
      setCornerError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const header = (
    <header className="topbar">
      <h1><Link to="/" className="home-link">Badminton Movement Analytics</Link></h1>
      <span className="upload-title" title={title}>{title}</span>
      <span className="spacer" />
      {status?.expires_at && <span className="hint">Deleted on {formatDate(status.expires_at)}</span>}
      <CopyLink />
      <Link to="/" className="button-link">New upload</Link>
    </header>
  )

  if (!status) {
    return (
      <div className="page">
        {header}
        <div className="status-card card">
          {loadError ? <><h2>Analysis not found</h2><p>{loadError}</p><Link to="/">Upload a video</Link></> : <p>Loading…</p>}
        </div>
      </div>
    )
  }

  const pickingCorners = status.state === 'needs_corners' || (retrying && status.can_retry)
  if (pickingCorners && status.video) {
    return (
      <div className="page">
        {header}
        <div className="picker-page">
          <CornerPicker imageUrl={api.courtImageUrl(id)} width={status.video.width} height={status.video.height}
            initial={status.corners} busy={busy} error={cornerError} onSubmit={(c) => void submitCorners(c)} />
          {retrying && <button className="link-button" onClick={() => setRetrying(false)}>Back</button>}
        </div>
      </div>
    )
  }

  if (status.state === 'failed') {
    return (
      <div className="page">
        {header}
        <div className="status-card card">
          <h2>We could not analyse this video</h2>
          <p className="failure">{status.error}</p>
          {status.checks && <Checks checks={status.checks} />}
          <div className="row">
            {status.can_retry && (
              <button className="primary" onClick={() => setRetrying(true)}>Adjust the court corners and retry</button>
            )}
            <Link to="/" className="button-link">Upload another video</Link>
          </div>
        </div>
      </div>
    )
  }

  if (!done) {
    const pct = Math.round((status.progress ?? 0) * 100)
    const waiting = status.state === 'queued'
    return (
      <div className="page">
        {header}
        <div className="status-card card">
          <h2>{status.state === 'processing' ? 'Analysing your video' : waiting ? 'Waiting in line' : 'Checking your video'}</h2>
          {waiting && status.queue_position !== null && status.queue_position > 0 && (
            <p>{status.queue_position === 1 ? 'You are next.' : `${status.queue_position - 1} video(s) ahead of yours.`}</p>
          )}
          <div className="progress" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}
            aria-label="Analysis progress">
            <div className={waiting ? 'waiting' : ''} style={{ width: `${waiting ? 100 : pct}%` }} />
          </div>
          <p className="hint">{status.step ?? ''}{status.state === 'processing' ? ` · ${pct}%` : ''}</p>
          {(waiting || status.state === 'processing') && <p className="hint">{estimate(status)}</p>}
          <p>You can close this page and come back later with the link: copy it now.</p>
          <CopyLink />
        </div>
      </div>
    )
  }

  const warnings = (status.checks ?? []).filter((c) => c.level === 'warn')
  return (
    <div className="app">
      {header}
      {warnings.length > 0 && (
        <details className="notice">
          <summary>Some results may be less reliable: {warnings.map((w) => w.name).join(', ')}. Details</summary>
          <Checks checks={status.checks!} />
        </details>
      )}
      {loadError && <div className="error" role="alert">{loadError}</div>}
      <LazyWorkspace movement={named?.movement ?? null} metrics={named?.metrics ?? null} analysis={named?.analysis ?? null}
        loading={!loadError} videoUrl={api.uploadVideoUrl(id)} tab={tab} onTab={setTab}
        renderNotes={({ currentTime, playerNames, seekTime }) => (
          <div className="notes-panel">
            <UploadDetails status={status} onSaved={setStatus} shirtColours={Object.fromEntries(
              Object.entries(data?.movement.players ?? {}).map(([k, p]) => [k, p.shirt_colour]))} />
            <Notes store={api.uploadNotes(id)} currentTime={currentTime} onSeekTime={seekTime}
              playerNames={playerNames} />
          </div>
        )} />
    </div>
  )
}

/** Title and player names for an upload (shown instead of the file name and P1/P2). */
function UploadDetails({ status, onSaved, shirtColours }: {
  status: UploadStatus
  onSaved: (s: UploadStatus) => void
  shirtColours: Record<string, string>
}) {
  const [editing, setEditing] = useState(false)
  const [title, setTitle] = useState(status.title ?? '')
  const [p1, setP1] = useState(status.names?.P1 ?? '')
  const [p2, setP2] = useState(status.names?.P2 ?? '')
  const [error, setError] = useState<string | null>(null)

  const save = async (e: FormEvent) => {
    e.preventDefault()
    try {
      onSaved(await api.updateUpload(status.id, { title: title || null, names: { P1: p1, P2: p2 } }))
      setEditing(false)
      setError(null)
    } catch (err) {
      setError((err as Error).message)
    }
  }

  const swatch = (k: string) => <span className="swatch" style={{ background: shirtColours[k] ?? '#888' }} />
  if (!editing) {
    return (
      <div className="match-details">
        <div className="row spread">
          <h3>{status.title || 'Untitled match'}</h3>
          <button onClick={() => setEditing(true)}>Edit names</button>
        </div>
        <p className="hint">
          {swatch('P1')} {status.names?.P1 || 'P1'} · {swatch('P2')} {status.names?.P2 || 'P2'}
          {' '}(players are told apart by shirt colour)
        </p>
      </div>
    )
  }
  return (
    <form className="panel-form match-details" onSubmit={save}>
      <label>Title<input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200}
        placeholder="e.g. Club league, game 1" /></label>
      <label>{swatch('P1')} Player in this shirt colour (P1)<input value={p1} onChange={(e) => setP1(e.target.value)} maxLength={60} /></label>
      <label>{swatch('P2')} Player in this shirt colour (P2)<input value={p2} onChange={(e) => setP2(e.target.value)} maxLength={60} /></label>
      {error && <p className="form-error" role="alert">{error}</p>}
      <div className="row">
        <button type="submit" className="primary">Save</button>
        <button type="button" onClick={() => setEditing(false)}>Cancel</button>
      </div>
    </form>
  )
}
