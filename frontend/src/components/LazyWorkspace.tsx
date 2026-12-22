import { lazy, Suspense } from 'react'
import type { ComponentProps } from 'react'
import type { Workspace as WorkspaceType } from './Workspace'

// The replay pulls in Three.js (most of the bundle); load it only when results are shown, so the
// upload page and the corner picker open quickly on phones.
const Workspace = lazy(() => import('./Workspace').then((m) => ({ default: m.Workspace })))

export function LazyWorkspace(props: ComponentProps<typeof WorkspaceType>) {
  return (
    <Suspense fallback={<main className="main"><div className="stage"><div className="stage-note">Loading the replay…</div></div></main>}>
      <Workspace {...props} />
    </Suspense>
  )
}
