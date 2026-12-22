import { useCallback, useEffect, useRef, useState } from 'react'
import type { RefObject } from 'react'

/**
 * Playback clock in video frames. When the source video is shown and playing, it is the
 * master clock (so the 3D view never drifts from the footage); otherwise time advances
 * from requestAnimationFrame at the chosen speed.
 */
export function usePlayback(totalFrames: number, fps: number, videoRef: RefObject<HTMLVideoElement | null>,
  videoOn: boolean) {
  const [frame, setFrame] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [speed, setSpeed] = useState(1)
  const frameRef = useRef(0)

  useEffect(() => {
    if (!playing || !totalFrames) return
    let last = performance.now()
    let id = 0
    const tick = (now: number) => {
      const dt = (now - last) / 1000
      last = now
      const v = videoOn ? videoRef.current : null
      let f = v && !v.paused && v.readyState >= 2 ? v.currentTime * fps : frameRef.current + dt * fps * speed
      if (f >= totalFrames - 1) {
        f = totalFrames - 1
        setPlaying(false)
      }
      frameRef.current = f
      setFrame(f)
      id = requestAnimationFrame(tick)
    }
    id = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(id)
  }, [playing, speed, fps, totalFrames, videoOn, videoRef])

  // Keep the video element in step with play/pause/speed.
  useEffect(() => {
    const v = videoRef.current
    if (!v || !videoOn) return
    v.playbackRate = speed
    if (playing) {
      if (Math.abs(v.currentTime - frameRef.current / fps) > 0.1) v.currentTime = frameRef.current / fps
      v.play().catch(() => undefined)
    } else {
      v.pause()
    }
  }, [playing, speed, fps, videoOn, videoRef])

  const seek = useCallback((f: number) => {
    const clamped = Math.max(0, Math.min(totalFrames - 1, f))
    frameRef.current = clamped
    setFrame(clamped)
    const v = videoRef.current
    if (v && videoOn) v.currentTime = clamped / fps
  }, [totalFrames, fps, videoOn, videoRef])

  return { frame, playing, setPlaying, speed, setSpeed, seek }
}
