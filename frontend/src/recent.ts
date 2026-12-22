// Links to this browser's own uploads. There are no accounts, so the link is the only way back
// to an analysis; keeping it here means people can find it again from the home page.

export interface RecentUpload {
  id: string
  name: string
  created: string // ISO time
}

const KEY = 'badminton.recentUploads'

export function recentUploads(retentionDays: number): RecentUpload[] {
  try {
    const all = JSON.parse(localStorage.getItem(KEY) ?? '[]') as RecentUpload[]
    const cutoff = Date.now() - retentionDays * 86400_000
    return all.filter((u) => typeof u.id === 'string' && Date.parse(u.created) > cutoff)
  } catch {
    return []
  }
}

export function rememberUpload(u: RecentUpload): void {
  try {
    const all = (JSON.parse(localStorage.getItem(KEY) ?? '[]') as RecentUpload[]).filter((x) => x.id !== u.id)
    localStorage.setItem(KEY, JSON.stringify([u, ...all].slice(0, 20)))
  } catch { /* storage full or blocked: the link still works */ }
}

export function forgetUpload(id: string): void {
  try {
    const all = (JSON.parse(localStorage.getItem(KEY) ?? '[]') as RecentUpload[]).filter((x) => x.id !== id)
    localStorage.setItem(KEY, JSON.stringify(all))
  } catch { /* ignore */ }
}
