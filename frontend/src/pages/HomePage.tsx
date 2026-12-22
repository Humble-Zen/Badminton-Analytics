import { useEffect, useRef, useState } from 'react'
import type { ChangeEvent, DragEvent } from 'react'
import { AngleGuide } from '../components/AngleGuide'
import { sendVideo } from '../data'
import type { AppConfig } from '../data'
import { recentUploads, rememberUpload } from '../recent'
import { Link, navigate } from '../router'

const ACCEPT = '.mp4,.mov,.m4v,.avi,.mkv,.webm,.mts,.3gp,video/*'

/** Length from the file's metadata, or null if this browser cannot read the format (the server checks again). */
function videoDuration(file: File): Promise<number | null> {
  return new Promise((resolve) => {
    const v = document.createElement('video')
    const url = URL.createObjectURL(file)
    let settled = false
    const done = (d: number | null) => {
      if (settled) return
      settled = true
      v.onerror = null
      v.removeAttribute('src') // stop loading before the object URL goes away
      v.load()
      URL.revokeObjectURL(url)
      resolve(d)
    }
    v.preload = 'metadata'
    v.onloadedmetadata = () => done(Number.isFinite(v.duration) ? v.duration : null)
    v.onerror = () => done(null)
    setTimeout(() => done(null), 8000)
    v.src = url
  })
}

function formatSize(bytes: number): string {
  return bytes > 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(0)} MB` : `${(bytes / 1024).toFixed(0)} KB`
}

function formatDuration(s: number): string {
  return `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, '0')}`
}

export function HomePage({ config, configError }: { config: AppConfig | null; configError: string | null }) {
  const [file, setFile] = useState<File | null>(null)
  const [duration, setDuration] = useState<number | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [progress, setProgress] = useState<number | null>(null)
  const [dragOver, setDragOver] = useState(false)
  const abortRef = useRef<(() => void) | null>(null)
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => { document.title = 'Badminton Movement Analytics' }, [])

  const maxMin = (config?.max_duration_s ?? 180) / 60
  const maxMb = config?.max_upload_mb ?? 300
  const days = config?.retention_days ?? 7
  const recent = recentUploads(days)

  const choose = async (f: File | undefined) => {
    setProblem(null)
    setDuration(null)
    setFile(f ?? null)
    if (!f) return
    if (f.size > maxMb * 1024 * 1024) {
      setProblem(`This file is ${formatSize(f.size)}. The limit is ${maxMb} MB: try exporting it at 720p or 1080p.`)
      return
    }
    const d = await videoDuration(f)
    setDuration(d)
    if (d !== null && d > maxMin * 60 + 1) {
      setProblem(`This video is ${formatDuration(d)} long. The limit is ${maxMin} minutes: please trim it to one `
        + 'game or a few rallies, then choose it again.')
    } else if (d !== null && d < 5) {
      setProblem('This video is shorter than 5 seconds: there is not enough play to analyse.')
    }
  }

  const start = async () => {
    if (!file || problem) return
    setProgress(0)
    const { done, abort } = sendVideo(file, setProgress)
    abortRef.current = abort
    try {
      const status = await done
      rememberUpload({ id: status.id, name: file.name, created: new Date().toISOString() })
      navigate(`/a/${status.id}`)
    } catch (e) {
      setProblem((e as Error).message)
      setProgress(null)
    } finally {
      abortRef.current = null
    }
  }

  const onDrop = (e: DragEvent) => {
    e.preventDefault()
    setDragOver(false)
    if (progress === null) void choose(e.dataTransfer.files[0])
  }

  return (
    <div className="page">
      <header className="topbar">
        <h1>Badminton Movement Analytics</h1>
        <span className="spacer" />
        {config && !config.public && <Link to="/library" className="button-link">Match library</Link>}
      </header>

      <div className="home">
        <section className="hero">
          <h2>See how you move on court</h2>
          <p>
            Upload up to {maxMin} minutes of a singles game filmed from behind the court. You get a 3D replay of both
            players, distance and speed, rallies, each player's base position and recovery, and footwork to each
            corner. No account needed.
          </p>
        </section>

        {configError && <div className="error" role="alert">{configError}</div>}

        <div className="home-grid">
          <section className="card">
            <h3><span className="step">1</span> Film it like this</h3>
            <AngleGuide />
            <ul className="checklist">
              <li className="do">Camera fixed on a tripod or stand: no zooming, panning or hand-held filming</li>
              <li className="do">Raised (at least 2 m, e.g. a balcony or high stand) and behind one baseline</li>
              <li className="do">The whole court in view: both baselines and both sidelines</li>
              <li className="do">Singles, with the two players in clearly different shirt colours</li>
              <li className="do">Landscape, 720p or better, at least 25 frames per second</li>
              <li className="dont">Not from the side of the court, and no other people walking on court</li>
            </ul>
          </section>

          <section className="card">
            <h3><span className="step">2</span> Upload your video</h3>
            <div className={dragOver ? 'dropzone over' : 'dropzone'}
              onDragOver={(e) => { e.preventDefault(); setDragOver(true) }} onDragLeave={() => setDragOver(false)}
              onDrop={onDrop}>
              <p>Drag a video here, or</p>
              <button onClick={() => inputRef.current?.click()} disabled={progress !== null}>Choose a file</button>
              <input ref={inputRef} type="file" accept={ACCEPT} hidden
                onChange={(e: ChangeEvent<HTMLInputElement>) => void choose(e.target.files?.[0])} />
              <p className="hint">Up to {maxMin} minutes and {maxMb} MB. MP4 or MOV from a phone or camera works.</p>
            </div>

            {file && (
              <div className="file-info">
                <strong>{file.name}</strong>
                <span>{formatSize(file.size)}{duration !== null ? ` · ${formatDuration(duration)}` : ''}</span>
              </div>
            )}
            {problem && <p className="form-error" role="alert">{problem}</p>}

            {progress !== null ? (
              <div className="upload-progress">
                <div className="progress" role="progressbar" aria-valuenow={Math.round(progress * 100)}
                  aria-valuemin={0} aria-valuemax={100} aria-label="Upload progress">
                  <div style={{ width: `${progress * 100}%` }} />
                </div>
                <div className="row spread">
                  <span>{progress < 1 ? `Uploading… ${Math.round(progress * 100)}%` : 'Upload complete, opening…'}</span>
                  {progress < 1 && <button onClick={() => abortRef.current?.()}>Cancel</button>}
                </div>
              </div>
            ) : (
              <button className="primary big" disabled={!file || !!problem} onClick={() => void start()}>
                Upload and continue
              </button>
            )}

            <p className="hint privacy">
              You get a private link to your analysis: anyone you share it with can see it and add notes, so keep it
              to come back later. Videos and results are deleted after {days} days.
              {config && config.uploads_per_day > 0 ? ` Up to ${config.uploads_per_day} uploads a day.` : ''}
            </p>
          </section>
        </div>

        {recent.length > 0 && (
          <section className="card recent">
            <h3>Your recent analyses (on this browser)</h3>
            <ul>
              {recent.map((u) => (
                <li key={u.id}>
                  <Link to={`/a/${u.id}`}>{u.name}</Link>
                  <span className="hint"> · uploaded {new Date(u.created).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}</span>
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>
    </div>
  )
}
