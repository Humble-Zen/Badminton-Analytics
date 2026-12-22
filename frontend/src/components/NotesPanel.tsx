import { useEffect, useState } from 'react'
import type { FormEvent, KeyboardEvent } from 'react'
import { api, formatTime } from '../data'
import type { Match, Note, NoteStore, RunSummary } from '../data'

interface Props {
  run: RunSummary
  match: Match | null
  currentTime: number
  onSeekTime: (seconds: number) => void
  /** Called after the match was created, edited or deleted, so lists refresh. */
  onMatchChanged: () => void
  playerNames: Record<string, string>
}

type PlayerTag = '' | 'P1' | 'P2'

/** SQLite datetime('now') is UTC without a zone marker; show it in the user's local time. */
export function localTime(utc: string): string {
  const d = new Date(utc.replace(' ', 'T') + 'Z')
  return Number.isNaN(d.getTime()) ? utc : d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
}

export function NotesPanel({ run, match, currentTime, onSeekTime, onMatchChanged, playerNames }: Props) {
  if (!match) return <SaveMatchForm run={run} onSaved={onMatchChanged} />
  return (
    <div className="notes-panel">
      <MatchDetails match={match} onChanged={onMatchChanged} />
      <Notes store={api.matchNotes(match.id)} currentTime={currentTime} onSeekTime={onSeekTime}
        playerNames={playerNames} onCountChanged={onMatchChanged} />
    </div>
  )
}

function SaveMatchForm({ run, onSaved }: { run: RunSummary; onSaved: () => void }) {
  const names = Object.values(run.players)
  const [name, setName] = useState(names.length ? names.join(' vs ') : run.id)
  const [date, setDate] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await api.createMatch(run.id, name, date || null)
      onSaved()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="panel-form" onSubmit={submit}>
      <h3>Save this match</h3>
      <p className="hint">Save the processed video as a match to keep notes and reopen it later.</p>
      <label>Match name<input value={name} onChange={(e) => setName(e.target.value)} required maxLength={200} /></label>
      <label>Date<input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></label>
      {error && <p className="form-error" role="alert">{error}</p>}
      <button type="submit" className="primary" disabled={busy || !name.trim()}>Save match</button>
    </form>
  )
}

function MatchDetails({ match, onChanged }: { match: Match; onChanged: () => void }) {
  const [editing, setEditing] = useState(false)
  const [name, setName] = useState(match.name)
  const [date, setDate] = useState(match.match_date ?? '')
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    setName(match.name)
    setDate(match.match_date ?? '')
    setEditing(false)
  }, [match.id, match.name, match.match_date])

  const save = async (e: FormEvent) => {
    e.preventDefault()
    try {
      await api.updateMatch(match.id, { name, match_date: date || null })
      setError(null)
      onChanged()
    } catch (err) {
      setError((err as Error).message)
    }
  }

  const remove = async () => {
    if (!window.confirm(`Delete "${match.name}" and its ${match.note_count} note(s)? The processed video data is kept.`)) return
    try {
      await api.deleteMatch(match.id)
      onChanged()
    } catch (err) {
      setError((err as Error).message)
    }
  }

  if (editing) {
    return (
      <form className="panel-form match-details" onSubmit={save}>
        <label>Match name<input value={name} onChange={(e) => setName(e.target.value)} required maxLength={200} /></label>
        <label>Date<input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></label>
        {error && <p className="form-error" role="alert">{error}</p>}
        <div className="row">
          <button type="submit" className="primary" disabled={!name.trim()}>Save</button>
          <button type="button" onClick={() => setEditing(false)}>Cancel</button>
          <button type="button" className="danger" onClick={remove}>Delete match</button>
        </div>
      </form>
    )
  }
  return (
    <div className="match-details">
      <div className="row spread">
        <h3>{match.name}</h3>
        <button onClick={() => setEditing(true)}>Edit</button>
      </div>
      <p className="hint">
        {match.match_date ?? 'No date set'} · {match.video ?? 'no video'} · saved {localTime(match.created_at)}
      </p>
      {error && <p className="form-error" role="alert">{error}</p>}
    </div>
  )
}

interface NotesProps {
  store: NoteStore
  currentTime: number
  onSeekTime: (s: number) => void
  playerNames: Record<string, string>
  onCountChanged?: () => void
}

/** Timestamped notes, stored on a saved match or on a public upload (see NoteStore). */
export function Notes({ store, currentTime, onSeekTime, playerNames, onCountChanged }: NotesProps) {
  const [notes, setNotes] = useState<Note[]>([])
  const [body, setBody] = useState('')
  const [pinTime, setPinTime] = useState(true)
  const [player, setPlayer] = useState<PlayerTag>('')
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let live = true
    store.list().then((n) => live && setNotes(n)).catch((e: Error) => live && setError(e.message))
    return () => { live = false }
    // store is rebuilt on each render; its key names the note list
  }, [store.key])

  const add = async (e?: FormEvent) => {
    e?.preventDefault()
    if (!body.trim()) return
    try {
      const note = await store.create({
        body, timestamp_s: pinTime ? Math.round(currentTime * 10) / 10 : null, player: player || null,
      })
      setNotes((n) => [note, ...n])
      setBody('')
      setError(null)
      onCountChanged?.()
    } catch (err) {
      setError((err as Error).message)
    }
  }

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) void add()
  }

  return (
    <div className="notes">
      <form className="panel-form" onSubmit={add}>
        <label>New note
          <textarea value={body} onChange={(e) => setBody(e.target.value)} onKeyDown={onKeyDown} rows={3}
            placeholder="What did you notice? (Ctrl+Enter to save)" maxLength={5000} />
        </label>
        <div className="row">
          <label className="toggle">
            <input type="checkbox" checked={pinTime} onChange={(e) => setPinTime(e.target.checked)} />
            At {formatTime(currentTime)}
          </label>
          <select value={player} onChange={(e) => setPlayer(e.target.value as PlayerTag)} aria-label="Player">
            <option value="">Both players</option>
            {Object.entries(playerNames).map(([k, n]) => <option key={k} value={k}>{n}</option>)}
          </select>
          <button type="submit" className="primary" disabled={!body.trim()}>Add</button>
        </div>
        {error && <p className="form-error" role="alert">{error}</p>}
      </form>

      {notes.length === 0
        ? <p className="hint">No notes yet. Pause on a moment worth discussing and add one.</p>
        : (
          <ul className="note-list">
            {notes.map((n) => (
              <NoteItem key={n.id} note={n} store={store} playerNames={playerNames} onSeekTime={onSeekTime}
                onChanged={(updated) => setNotes((all) => all.map((x) => (x.id === updated.id ? updated : x)))}
                onDeleted={() => {
                  setNotes((all) => all.filter((x) => x.id !== n.id))
                  onCountChanged?.()
                }} />
            ))}
          </ul>
        )}
    </div>
  )
}

interface NoteItemProps {
  note: Note
  store: NoteStore
  playerNames: Record<string, string>
  onSeekTime: (s: number) => void
  onChanged: (n: Note) => void
  onDeleted: () => void
}

function NoteItem({ note, store, playerNames, onSeekTime, onChanged, onDeleted }: NoteItemProps) {
  const [editing, setEditing] = useState(false)
  const [body, setBody] = useState(note.body)
  const [player, setPlayer] = useState<PlayerTag>(note.player ?? '')
  const [error, setError] = useState<string | null>(null)

  const save = async (e: FormEvent) => {
    e.preventDefault()
    try {
      onChanged(await store.update(note.id, { body, player: player || null }))
      setEditing(false)
      setError(null)
    } catch (err) {
      setError((err as Error).message)
    }
  }

  const remove = async () => {
    if (!window.confirm('Delete this note?')) return
    try {
      await store.remove(note.id)
      onDeleted()
    } catch (err) {
      setError((err as Error).message)
    }
  }

  return (
    <li className="note">
      <div className="note-meta">
        {note.timestamp_s !== null && (
          <button className="time-chip" onClick={() => onSeekTime(note.timestamp_s!)}
            title="Jump the replay to this moment">
            ▶ {formatTime(note.timestamp_s)}
          </button>
        )}
        {note.player && <span className="tag">{playerNames[note.player] ?? note.player}</span>}
        <span className="note-date">{localTime(note.updated_at)}</span>
      </div>
      {editing ? (
        <form className="panel-form" onSubmit={save}>
          <textarea value={body} onChange={(e) => setBody(e.target.value)} rows={3} maxLength={5000} />
          <div className="row">
            <select value={player} onChange={(e) => setPlayer(e.target.value as PlayerTag)} aria-label="Player">
              <option value="">Both players</option>
              {Object.entries(playerNames).map(([k, n]) => <option key={k} value={k}>{n}</option>)}
            </select>
            <button type="submit" className="primary" disabled={!body.trim()}>Save</button>
            <button type="button" onClick={() => { setEditing(false); setBody(note.body) }}>Cancel</button>
          </div>
        </form>
      ) : (
        <p className="note-body">{note.body}</p>
      )}
      {!editing && (
        <div className="row note-actions">
          <button onClick={() => setEditing(true)}>Edit</button>
          <button className="danger" onClick={remove}>Delete</button>
        </div>
      )}
      {error && <p className="form-error" role="alert">{error}</p>}
    </li>
  )
}
