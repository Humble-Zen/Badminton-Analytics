import { useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import type { Overlays, ViewPreset } from '../court/CourtScene'
import { inSegment, preparePlayers, rallyIndexAt } from '../data'
import type { Analysis, Metrics, Movement } from '../data'
import { usePlayback } from '../usePlayback'
import { AnalysisPanel } from './AnalysisPanel'
import { PlaybackBar } from './PlaybackBar'
import { PlayersPanel } from './PlayersPanel'
import { Viewer } from './Viewer'

export type Tab = 'players' | 'analysis' | 'notes'

export interface NotesContext {
  currentTime: number
  playerNames: Record<string, string>
  /** pause and jump the replay to a moment (seconds) */
  seekTime: (seconds: number) => void
}

interface Props {
  movement: Movement | null
  metrics: Metrics | null
  analysis: Analysis | null
  videoUrl: string | null
  tab: Tab
  onTab: (tab: Tab) => void
  /** text for the Notes tab, e.g. "Notes (3)" */
  notesLabel?: string
  renderNotes: (ctx: NotesContext) => ReactNode
  /** shown in the 3D area while movement is loading and no error is displayed */
  loading?: boolean
}

/** The replay: 3D court, video picture-in-picture, sidebar tabs and the playback bar. */
export function Workspace({ movement, metrics, analysis, videoUrl, tab, onTab, notesLabel = 'Notes', renderNotes,
  loading }: Props) {
  const [trailSeconds, setTrailSeconds] = useState(5)
  const [visible, setVisible] = useState<Record<string, boolean>>({})
  const [focus, setFocus] = useState<string | null>(null)
  const [view, setView] = useState<{ preset: ViewPreset; nonce: number }>({ preset: 'broadcast', nonce: 0 })
  const [videoOn, setVideoOn] = useState(true)
  const [overlays, setOverlays] = useState<Overlays>({ heatmap: false, base: true, footwork: false })
  const videoRef = useRef<HTMLVideoElement>(null)

  const players = useMemo(() => (movement ? preparePlayers(movement) : []), [movement])
  const playerNames = useMemo(() => Object.fromEntries(players.map((p) => [p.key, p.name])), [players])
  const fps = movement?.fps ?? 30
  const totalFrames = movement?.frame_count ?? 0
  const pb = usePlayback(totalFrames, fps, videoRef, videoOn)
  const { seek, setPlaying } = pb

  const options = useMemo(() => ({ trailFrames: Math.round(trailSeconds * fps), visible, focus, overlays }),
    [trailSeconds, fps, visible, focus, overlays])
  const rallyIdx = analysis ? rallyIndexAt(analysis, Math.floor(pb.frame)) : -1

  // Keyboard: space play/pause, arrows +-5 s, comma/period one frame.
  const frameRef = useRef(0)
  frameRef.current = pb.frame
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement).tagName
      if (tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA' || tag === 'BUTTON') return
      if (e.code === 'Space') {
        e.preventDefault()
        setPlaying((p) => !p)
      } else if (e.key === 'ArrowRight') seek(frameRef.current + 5 * fps)
      else if (e.key === 'ArrowLeft') seek(frameRef.current - 5 * fps)
      else if (e.key === '.') seek(Math.floor(frameRef.current) + 1)
      else if (e.key === ',') seek(Math.floor(frameRef.current) - 1)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [seek, setPlaying, fps])

  const tracked = movement ? inSegment(Math.floor(pb.frame), movement.main_view_segments) : true
  const tabButton = (t: Tab, label: string) => (
    <button role="tab" aria-selected={tab === t} className={tab === t ? 'tab active' : 'tab'} onClick={() => onTab(t)}>
      {label}
    </button>
  )

  return (
    <>
      <main className="main">
        <div className="stage">
          <Viewer players={players} analysis={analysis} frame={pb.frame} options={options} view={view} />
          {movement && !tracked && (
            <div className="stage-note">Camera view changed: no tracking for this part of the video</div>
          )}
          {!movement && loading && <div className="stage-note">Loading match…</div>}
          {videoOn && videoUrl && (
            <video ref={videoRef} className="video-pip" src={videoUrl} muted playsInline
              preload="auto" onLoadedMetadata={(e) => { e.currentTarget.currentTime = pb.frame / fps }} />
          )}
        </div>
        <aside className="sidebar">
          <div className="tabs" role="tablist">
            {tabButton('players', 'Players')}
            {tabButton('analysis', 'Analysis')}
            {tabButton('notes', notesLabel)}
          </div>
          {tab === 'players' ? (
            <PlayersPanel players={players} metrics={metrics} frame={pb.frame} fps={fps} visible={visible}
              onToggle={(k) => setVisible((v) => ({ ...v, [k]: v[k] === false }))}
              focus={focus} onFocus={setFocus} />
          ) : tab === 'analysis' ? (
            <AnalysisPanel analysis={analysis} frame={pb.frame} fps={fps} onSeekFrame={seek} />
          ) : renderNotes({
            currentTime: pb.frame / fps,
            playerNames,
            seekTime: (s) => {
              setPlaying(false)
              seek(s * fps)
            },
          })}
        </aside>
      </main>

      {movement && (
        <PlaybackBar frame={pb.frame} totalFrames={totalFrames} fps={fps} segments={movement.main_view_segments}
          playing={pb.playing} onPlayPause={() => setPlaying((p) => !p)} onSeek={seek}
          speed={pb.speed} onSpeed={pb.setSpeed} trailSeconds={trailSeconds} onTrail={setTrailSeconds}
          onView={(preset) => setView((v) => ({ preset, nonce: v.nonce + 1 }))}
          videoOn={videoOn} onVideo={setVideoOn}
          rallies={analysis?.rallies ?? []} currentRally={rallyIdx >= 0 ? analysis!.rallies[rallyIdx].id : null}
          overlays={overlays} onOverlays={setOverlays} hasAnalysis={analysis !== null} />
      )}
    </>
  )
}
