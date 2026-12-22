import { useEffect, useState } from 'react'
import './App.css'
import { api } from './data'
import type { AppConfig } from './data'
import { HomePage } from './pages/HomePage'
import { LibraryPage } from './pages/LibraryPage'
import { UploadPage } from './pages/UploadPage'
import { usePath } from './router'

/**
 * Pages:
 *   /          upload a video (anyone, no account)
 *   /a/<id>    one upload: corners, progress, then the replay and notes (the link is the key)
 *   /library   matches processed on this computer (hidden when the server runs in public mode)
 */
export default function App() {
  const path = usePath()
  const [config, setConfig] = useState<AppConfig | null>(null)
  const [configError, setConfigError] = useState<string | null>(null)

  useEffect(() => {
    api.config().then(setConfig).catch((e: Error) =>
      setConfigError(`Could not reach the server (${e.message}). Please try again in a moment.`))
  }, [])

  const upload = path.match(/^\/a\/([A-Za-z0-9_-]{16,64})\/?$/)
  if (upload) return <UploadPage key={upload[1]} id={upload[1]} />
  if (path.replace(/\/$/, '') === '/library' && config && !config.public) return <LibraryPage />
  return <HomePage config={config} configError={configError} />
}
