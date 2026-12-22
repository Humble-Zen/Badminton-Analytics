import { useEffect, useRef } from 'react'
import { CourtScene } from '../court/CourtScene'
import type { UpdateOptions, ViewPreset } from '../court/CourtScene'
import type { Analysis, PreparedPlayer } from '../data'

interface Props {
  players: PreparedPlayer[]
  analysis: Analysis | null
  frame: number
  options: UpdateOptions
  view: { preset: ViewPreset; nonce: number }
}

export function Viewer({ players, analysis, frame, options, view }: Props) {
  const containerRef = useRef<HTMLDivElement>(null)
  const sceneRef = useRef<CourtScene | null>(null)

  useEffect(() => {
    const scene = new CourtScene(containerRef.current!)
    sceneRef.current = scene
    return () => {
      scene.dispose()
      sceneRef.current = null
    }
  }, [])

  useEffect(() => {
    sceneRef.current?.setPlayers(players)
  }, [players])

  useEffect(() => {
    sceneRef.current?.setAnalysis(analysis, players)
  }, [analysis, players])

  useEffect(() => {
    sceneRef.current?.setView(view.preset)
  }, [view])

  useEffect(() => {
    sceneRef.current?.update(frame, options)
  }, [frame, options, players, analysis])

  return <div className="viewer" ref={containerRef} />
}
