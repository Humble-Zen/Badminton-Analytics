// Three.js scene: a to-scale badminton court, player markers and fading movement trails.
//
// Court coordinates from the pipeline are metres on the floor, origin at the net centre,
// +x right as seen from the camera, +y towards the far baseline. World space is y-up, so
// court (x, y) maps to world (x, 0, -y): the near baseline faces the default camera.

import * as THREE from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { Line2 } from 'three/addons/lines/Line2.js'
import { LineGeometry } from 'three/addons/lines/LineGeometry.js'
import { LineMaterial } from 'three/addons/lines/LineMaterial.js'
import { CSS2DObject, CSS2DRenderer } from 'three/addons/renderers/CSS2DRenderer.js'
import { CORNERS, ownHalfToCourt, periodAt } from '../data'
import type { Analysis, PreparedPlayer } from '../data'

// BWF dimensions (metres)
const HALF_L = 6.7
const HALF_W = 3.05
const SINGLES_HALF_W = 2.59
const SHORT_SERVICE = 1.98
const DOUBLES_LONG_SERVICE = HALF_L - 0.76
const NET_HEIGHT = 1.55
const NET_DEPTH = 0.76
const LINE_WIDTH = 0.04

const COURT_GREEN = new THREE.Color('#2f7d5b')
const SURROUND_BLUE = '#27467f'

export type ViewPreset = 'broadcast' | 'top' | 'side' | 'far'

const VIEWS: Record<ViewPreset, { pos: [number, number, number]; target: [number, number, number] }> = {
  broadcast: { pos: [0, 9.5, 15.5], target: [0, 0, 0.8] },
  top: { pos: [0, 23, 0.001], target: [0, 0, 0] },
  side: { pos: [15, 7, 0], target: [0, 0, 0] },
  far: { pos: [0, 9.5, -15.5], target: [0, 0, -0.8] },
}

export interface UpdateOptions {
  trailFrames: number
  visible: Record<string, boolean>
  focus: string | null
  overlays: Overlays
}

export interface Overlays {
  heatmap: boolean
  base: boolean
  footwork: boolean
}

/** One player's analysis overlays for one period (one ends configuration). */
interface PlayerOverlay {
  heatmap: THREE.Mesh
  base: THREE.Group
  footwork: THREE.Group
  baseLabels: HTMLElement[]
  footLabels: HTMLElement[]
}

interface PeriodOverlay {
  id: number
  players: Map<string, PlayerOverlay>
}

interface PlayerVisual {
  player: PreparedPlayer
  marker: THREE.Group
  materials: THREE.MeshStandardMaterial[]
  trail: Line2
  trailMaterial: LineMaterial
  label: CSS2DObject
  lastKey: string
}

export class CourtScene {
  private readonly container: HTMLElement
  private readonly renderer: THREE.WebGLRenderer
  private readonly labelRenderer: CSS2DRenderer
  private readonly scene = new THREE.Scene()
  private readonly camera: THREE.PerspectiveCamera
  private readonly controls: OrbitControls
  private readonly resizeObserver: ResizeObserver
  private visuals: PlayerVisual[] = []
  private frameId = 0
  private analysis: Analysis | null = null
  private overlays: PeriodOverlay[] = []

  constructor(container: HTMLElement) {
    this.container = container
    this.renderer = new THREE.WebGLRenderer({ antialias: true })
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2))
    this.renderer.shadowMap.enabled = true
    this.renderer.shadowMap.type = THREE.PCFShadowMap
    container.appendChild(this.renderer.domElement)

    this.labelRenderer = new CSS2DRenderer()
    this.labelRenderer.domElement.className = 'label-layer'
    container.appendChild(this.labelRenderer.domElement)

    this.scene.background = new THREE.Color('#0e1522')
    this.camera = new THREE.PerspectiveCamera(42, 1, 0.1, 200)
    this.controls = new OrbitControls(this.camera, this.renderer.domElement)
    this.controls.enableDamping = true
    this.controls.maxPolarAngle = Math.PI / 2 - 0.05
    this.controls.minDistance = 4
    this.controls.maxDistance = 45
    this.setView('broadcast')

    this.buildLights()
    this.buildCourt()
    this.buildNet()

    this.resizeObserver = new ResizeObserver(() => this.resize())
    this.resizeObserver.observe(container)
    this.resize()

    const loop = () => {
      this.controls.update()
      this.renderer.render(this.scene, this.camera)
      this.labelRenderer.render(this.scene, this.camera)
      this.frameId = requestAnimationFrame(loop)
    }
    loop()
  }

  setView(preset: ViewPreset): void {
    const v = VIEWS[preset]
    this.camera.position.set(...v.pos)
    this.controls.target.set(...v.target)
    this.controls.update()
  }

  setPlayers(players: PreparedPlayer[]): void {
    for (const v of this.visuals) this.removeVisual(v)
    this.visuals = players.map((p) => this.createVisual(p))
    this.resize()
  }

  /** Build heatmap, base and footwork overlays for every period of the analysis. */
  setAnalysis(analysis: Analysis | null, players: PreparedPlayer[]): void {
    this.clearOverlays()
    this.analysis = analysis
    if (!analysis) return
    for (const period of analysis.periods) {
      const spans = analysis.rallies.filter((r) => r.period === period.id).map((r) => [r.start, r.end] as const)
      const perPlayer = new Map<string, PlayerOverlay>()
      players.forEach((p, i) => {
        const stats = period.players[p.key]
        if (!stats) return
        const baseLabels: HTMLElement[] = []
        const footLabels: HTMLElement[] = []
        const heatmap = this.buildHeatmap(p, spans, 0.0026 + i * 0.0003)
        const base = this.buildBaseMarker(p.colour, stats.base, baseLabels)
        const footwork = this.buildFootwork(p.colour, stats, period.near === p.key, footLabels)
        heatmap.visible = base.visible = footwork.visible = false
        for (const el of [...baseLabels, ...footLabels]) el.style.display = 'none'
        this.scene.add(heatmap, base, footwork)
        perPlayer.set(p.key, { heatmap, base, footwork, baseLabels, footLabels })
      })
      this.overlays.push({ id: period.id, players: perPlayer })
    }
  }

  /** Move markers and redraw trails for a (possibly fractional) video frame. */
  update(frame: number, opts: UpdateOptions): void {
    const f = Math.floor(frame)
    this.updateOverlays(f, opts)
    for (const v of this.visuals) {
      const p = v.player
      const shown = opts.visible[p.key] !== false
      const idx = f >= 0 && f < p.indexOfFrame.length ? p.indexOfFrame[f] : -1
      const present = shown && idx >= 0
      v.marker.visible = present
      v.label.visible = present
      v.label.element.style.display = present ? '' : 'none'

      const dimmed = opts.focus !== null && opts.focus !== p.key
      const opacity = dimmed ? 0.25 : 1
      for (const m of v.materials) {
        m.opacity = opacity
        m.transparent = dimmed
      }
      v.trailMaterial.opacity = dimmed ? 0.2 : 1
      v.trailMaterial.transparent = dimmed
      v.label.element.style.opacity = String(opacity)
      if (!present) {
        v.trail.visible = false
        continue
      }
      v.marker.position.set(p.x[idx], 0, -p.y[idx])

      // Rebuild the trail only when its contents change (new data frame or new length).
      const key = `${idx}:${opts.trailFrames}`
      if (key === v.lastKey) continue
      v.lastKey = key
      this.rebuildTrail(v, idx, opts.trailFrames)
    }
  }

  dispose(): void {
    cancelAnimationFrame(this.frameId)
    this.resizeObserver.disconnect()
    for (const v of this.visuals) this.removeVisual(v)
    this.clearOverlays()
    this.controls.dispose()
    this.scene.traverse((o) => {
      if (o instanceof THREE.Mesh) {
        o.geometry.dispose()
        const mats = Array.isArray(o.material) ? o.material : [o.material]
        mats.forEach((m) => m.dispose())
      }
    })
    this.renderer.dispose()
    this.renderer.domElement.remove()
    this.labelRenderer.domElement.remove()
  }

  private updateOverlays(frame: number, opts: UpdateOptions): void {
    const period = this.analysis ? periodAt(this.analysis, frame) : null
    const show = (els: HTMLElement[], on: boolean) => { for (const el of els) el.style.display = on ? '' : 'none' }
    for (const o of this.overlays) {
      const active = period?.id === o.id
      for (const [key, v] of o.players) {
        const shown = active && opts.visible[key] !== false
        const dimmed = opts.focus !== null && opts.focus !== key
        v.heatmap.visible = shown && opts.overlays.heatmap
        ;(v.heatmap.material as THREE.MeshBasicMaterial).opacity = dimmed ? 0.3 : 1
        v.base.visible = shown && opts.overlays.base
        v.footwork.visible = shown && opts.overlays.footwork && !dimmed
        show(v.baseLabels, v.base.visible)
        show(v.footLabels, v.footwork.visible)
      }
    }
  }

  private clearOverlays(): void {
    for (const o of this.overlays) {
      for (const v of o.players.values()) {
        for (const obj of [v.heatmap, v.base, v.footwork]) {
          obj.removeFromParent()
          obj.traverse((child) => {
            if (child instanceof THREE.Mesh) {
              child.geometry.dispose()
              const mat = child.material as THREE.MeshBasicMaterial
              mat.map?.dispose()
              mat.dispose()
            }
          })
        }
        for (const el of [...v.baseLabels, ...v.footLabels]) el.remove()
      }
    }
    this.overlays = []
  }

  /** Floor heatmap of where a player stood during the given rallies, in their colour. */
  private buildHeatmap(p: PreparedPlayer, spans: readonly (readonly [number, number])[], height: number): THREE.Mesh {
    const margin = 1
    const W = 2 * HALF_W + 2 * margin
    const L = 2 * HALF_L + 2 * margin
    const cell = 0.08
    const nx = Math.round(W / cell)
    const ny = Math.round(L / cell)
    const grid = new Float32Array(nx * ny)
    for (const [a, b] of spans) {
      for (let f = a; f <= b && f < p.indexOfFrame.length; f++) {
        const i = p.indexOfFrame[f]
        if (i < 0) continue
        const gx = Math.floor((p.x[i] + W / 2) / cell)
        const gy = Math.floor((L / 2 - p.y[i]) / cell) // canvas row 0 = far end
        if (gx >= 0 && gx < nx && gy >= 0 && gy < ny) grid[gy * nx + gx] += 1
      }
    }
    blur2d(grid, nx, ny, 4)
    let max = 0
    for (const v of grid) max = Math.max(max, v)
    const canvas = document.createElement('canvas')
    canvas.width = nx
    canvas.height = ny
    const ctx = canvas.getContext('2d')!
    const img = ctx.createImageData(nx, ny)
    const c = new THREE.Color(p.colour)
    for (let k = 0; k < grid.length && max > 0; k++) {
      const v = grid[k] / max
      if (v < 0.03) continue
      img.data[k * 4] = Math.round(c.r * 255)
      img.data[k * 4 + 1] = Math.round(c.g * 255)
      img.data[k * 4 + 2] = Math.round(c.b * 255)
      img.data[k * 4 + 3] = Math.round(Math.min(1, Math.pow(v, 0.6)) * 0.85 * 255)
    }
    ctx.putImageData(img, 0, 0)
    const texture = new THREE.CanvasTexture(canvas)
    texture.colorSpace = THREE.SRGBColorSpace
    const mesh = new THREE.Mesh(
      new THREE.PlaneGeometry(W, L),
      new THREE.MeshBasicMaterial({ map: texture, transparent: true, depthWrite: false }),
    )
    mesh.rotation.x = -Math.PI / 2
    mesh.position.y = height
    return mesh
  }

  private buildBaseMarker(colour: string, base: { x: number; y: number }, labels: HTMLElement[]): THREE.Group {
    const g = new THREE.Group()
    const mat = new THREE.MeshBasicMaterial({ color: colour, side: THREE.DoubleSide, depthWrite: false })
    const ring = new THREE.Mesh(new THREE.RingGeometry(0.44, 0.52, 48), mat)
    ring.rotation.x = -Math.PI / 2
    g.add(ring)
    for (const angle of [Math.PI / 4, -Math.PI / 4]) {
      const bar = new THREE.Mesh(new THREE.PlaneGeometry(0.5, 0.06), mat.clone())
      bar.rotation.x = -Math.PI / 2
      bar.rotation.z = angle
      g.add(bar)
    }
    const el = document.createElement('div')
    el.className = 'overlay-label'
    el.textContent = 'Base'
    el.title = 'Most-used position during rallies in this period'
    labels.push(el)
    const label = new CSS2DObject(el)
    label.position.set(0, 0.05, 0.8)
    g.add(label)
    g.position.set(base.x, 0.013, -base.y)
    return g
  }

  /** Flat arrows from the base to each corner the player moved to; width ~ share of movements. */
  private buildFootwork(colour: string, stats: Analysis['periods'][number]['players'][string], near: boolean,
    labels: HTMLElement[]): THREE.Group {
    const g = new THREE.Group()
    const base = stats.base
    for (const corner of CORNERS) {
      const cs = stats.corners[corner]
      if (!cs.count || !cs.target) continue
      const t = ownHalfToCourt(cs.target, near)
      const dx = t.x - base.x
      const dy = t.y - base.y
      const len = Math.hypot(dx, dy)
      const start = 0.6
      const headL = 0.35
      if (len - headL <= start + 0.1) continue
      const w = 0.05 + 0.5 * cs.share
      const headW = w * 1.6 + 0.14
      const s = new THREE.Shape()
      s.moveTo(start, -w / 2)
      s.lineTo(len - headL, -w / 2)
      s.lineTo(len - headL, -headW / 2)
      s.lineTo(len, 0)
      s.lineTo(len - headL, headW / 2)
      s.lineTo(len - headL, w / 2)
      s.lineTo(start, w / 2)
      s.closePath()
      const arrow = new THREE.Mesh(new THREE.ShapeGeometry(s),
        new THREE.MeshBasicMaterial({ color: colour, transparent: true, opacity: 0.9, side: THREE.DoubleSide,
          depthWrite: false }))
      arrow.rotation.x = -Math.PI / 2
      arrow.rotation.z = Math.atan2(dy, dx)
      arrow.position.set(base.x, 0.015, -base.y)
      g.add(arrow)

      const el = document.createElement('div')
      el.className = 'overlay-label'
      el.textContent = `${Math.round(cs.share * 100)}%`
      el.title = `${corner}: ${cs.count} movements` +
        (cs.median_out_s !== null ? `, median ${cs.median_out_s} s to get there` : '') +
        (cs.median_recovery_s !== null ? `, ${cs.median_recovery_s} s back to base` : '')
      labels.push(el)
      const label = new CSS2DObject(el)
      label.position.set(t.x + (dx / len) * 0.4, 0.05, -(t.y + (dy / len) * 0.4))
      g.add(label)
    }
    return g
  }

  private resize(): void {
    const w = this.container.clientWidth
    const h = this.container.clientHeight
    if (!w || !h) return
    this.renderer.setSize(w, h)
    this.labelRenderer.setSize(w, h)
    this.camera.aspect = w / h
    this.camera.updateProjectionMatrix()
    for (const v of this.visuals) v.trailMaterial.resolution.set(w, h)
  }

  private buildLights(): void {
    this.scene.add(new THREE.HemisphereLight('#dfe9ff', '#2a2f3a', 1.6))
    const sun = new THREE.DirectionalLight('#ffffff', 2.2)
    sun.position.set(-6, 18, 8)
    sun.castShadow = true
    sun.shadow.mapSize.set(2048, 2048)
    const s = sun.shadow.camera
    s.left = -10
    s.right = 10
    s.top = 12
    s.bottom = -12
    s.near = 1
    s.far = 50
    this.scene.add(sun)
  }

  private buildCourt(): void {
    const floor = new THREE.Mesh(
      new THREE.PlaneGeometry(40, 46),
      new THREE.MeshStandardMaterial({ color: SURROUND_BLUE, roughness: 0.9 }),
    )
    floor.rotation.x = -Math.PI / 2
    floor.receiveShadow = true
    this.scene.add(floor)

    const mat = new THREE.Mesh(
      new THREE.PlaneGeometry(2 * HALF_W + 3, 2 * HALF_L + 4),
      new THREE.MeshStandardMaterial({ color: COURT_GREEN, roughness: 0.85 }),
    )
    mat.rotation.x = -Math.PI / 2
    mat.position.y = 0.002
    mat.receiveShadow = true
    this.scene.add(mat)

    const lines: [number, number, number, number][] = [
      [-HALF_W, HALF_L, HALF_W, HALF_L],
      [-HALF_W, -HALF_L, HALF_W, -HALF_L],
      [-HALF_W, -HALF_L, -HALF_W, HALF_L],
      [HALF_W, -HALF_L, HALF_W, HALF_L],
      [-SINGLES_HALF_W, -HALF_L, -SINGLES_HALF_W, HALF_L],
      [SINGLES_HALF_W, -HALF_L, SINGLES_HALF_W, HALF_L],
      [-HALF_W, SHORT_SERVICE, HALF_W, SHORT_SERVICE],
      [-HALF_W, -SHORT_SERVICE, HALF_W, -SHORT_SERVICE],
      [-HALF_W, DOUBLES_LONG_SERVICE, HALF_W, DOUBLES_LONG_SERVICE],
      [-HALF_W, -DOUBLES_LONG_SERVICE, HALF_W, -DOUBLES_LONG_SERVICE],
      [0, SHORT_SERVICE, 0, HALF_L],
      [0, -SHORT_SERVICE, 0, -HALF_L],
    ]
    const lineMat = new THREE.MeshStandardMaterial({ color: '#f4f4f0', roughness: 0.6 })
    for (const [x1, y1, x2, y2] of lines) {
      const len = Math.hypot(x2 - x1, y2 - y1) + LINE_WIDTH
      const geom = new THREE.PlaneGeometry(len, LINE_WIDTH)
      const line = new THREE.Mesh(geom, lineMat)
      line.rotation.x = -Math.PI / 2
      line.rotation.z = Math.atan2(y2 - y1, x2 - x1)
      line.position.set((x1 + x2) / 2, 0.004, -(y1 + y2) / 2)
      line.receiveShadow = true
      this.scene.add(line)
    }
  }

  private buildNet(): void {
    const postMat = new THREE.MeshStandardMaterial({ color: '#d9b43c', roughness: 0.5 })
    for (const x of [-HALF_W, HALF_W]) {
      const post = new THREE.Mesh(new THREE.CylinderGeometry(0.02, 0.02, NET_HEIGHT, 12), postMat)
      post.position.set(x, NET_HEIGHT / 2, 0)
      post.castShadow = true
      this.scene.add(post)
    }

    // Mesh texture: a fine dark grid on transparent background.
    const canvas = document.createElement('canvas')
    canvas.width = canvas.height = 64
    const ctx = canvas.getContext('2d')!
    ctx.strokeStyle = 'rgba(20, 20, 24, 0.9)'
    ctx.lineWidth = 3
    ctx.strokeRect(0, 0, 64, 64)
    const texture = new THREE.CanvasTexture(canvas)
    texture.wrapS = texture.wrapT = THREE.RepeatWrapping
    texture.repeat.set(2 * HALF_W / 0.05, NET_DEPTH / 0.05)
    texture.anisotropy = 4
    const net = new THREE.Mesh(
      new THREE.PlaneGeometry(2 * HALF_W, NET_DEPTH),
      new THREE.MeshStandardMaterial({
        map: texture, transparent: true, side: THREE.DoubleSide, depthWrite: false, opacity: 0.85,
      }),
    )
    net.position.set(0, NET_HEIGHT - NET_DEPTH / 2, 0)
    this.scene.add(net)

    const tape = new THREE.Mesh(
      new THREE.BoxGeometry(2 * HALF_W, 0.075, 0.012),
      new THREE.MeshStandardMaterial({ color: '#ffffff', roughness: 0.5 }),
    )
    tape.position.set(0, NET_HEIGHT - 0.0375, 0)
    tape.castShadow = true
    this.scene.add(tape)
  }

  private createVisual(player: PreparedPlayer): PlayerVisual {
    const colour = new THREE.Color(player.colour)
    const marker = new THREE.Group()
    const bodyMat = new THREE.MeshStandardMaterial({ color: colour, roughness: 0.45 })
    const ringMat = new THREE.MeshStandardMaterial({ color: colour, roughness: 0.6, side: THREE.DoubleSide })

    // Abstract marker: floor ring at the foot point plus a body-height capsule.
    const ring = new THREE.Mesh(new THREE.RingGeometry(0.26, 0.38, 40), ringMat)
    ring.rotation.x = -Math.PI / 2
    ring.position.y = 0.006
    marker.add(ring)
    const body = new THREE.Mesh(new THREE.CapsuleGeometry(0.2, 1.15, 6, 16), bodyMat)
    body.position.y = 0.2 + 1.15 / 2
    body.castShadow = true
    marker.add(body)
    this.scene.add(marker)

    const el = document.createElement('div')
    el.className = 'player-label'
    el.textContent = player.name
    el.style.borderColor = player.colour
    const label = new CSS2DObject(el)
    label.position.set(0, 1.95, 0)
    marker.add(label)

    const trailMaterial = new LineMaterial({ linewidth: 3.5, vertexColors: true, worldUnits: false })
    trailMaterial.resolution.set(this.container.clientWidth || 1, this.container.clientHeight || 1)
    const trail = new Line2(new LineGeometry(), trailMaterial)
    trail.visible = false
    this.scene.add(trail)

    return { player, marker, materials: [bodyMat, ringMat], trail, trailMaterial, label, lastKey: '' }
  }

  private rebuildTrail(v: PlayerVisual, idx: number, trailFrames: number): void {
    const p = v.player
    if (trailFrames <= 0) {
      v.trail.visible = false
      return
    }
    let start = idx
    while (start > 0 && p.run[start - 1] === p.run[idx] && p.frames[idx] - p.frames[start - 1] <= trailFrames) {
      start--
    }
    const n = idx - start + 1
    if (n < 2) {
      v.trail.visible = false
      return
    }
    const positions = new Float32Array(n * 3)
    const colours = new Float32Array(n * 3)
    const head = new THREE.Color(p.colour)
    const c = new THREE.Color()
    for (let k = 0; k < n; k++) {
      const i = start + k
      positions.set([p.x[i], 0.02, -p.y[i]], k * 3)
      // Fade from the court colour (oldest) to the player colour (newest).
      c.copy(COURT_GREEN).lerp(head, Math.pow(k / (n - 1), 0.7))
      colours.set([c.r, c.g, c.b], k * 3)
    }
    const geom = new LineGeometry()
    geom.setPositions(positions)
    geom.setColors(colours)
    v.trail.geometry.dispose()
    v.trail.geometry = geom
    v.trail.computeLineDistances()
    v.trail.visible = true
  }

  private removeVisual(v: PlayerVisual): void {
    v.label.element.remove()
    v.marker.removeFromParent()
    v.marker.traverse((o) => {
      if (o instanceof THREE.Mesh) o.geometry.dispose()
    })
    v.materials.forEach((m) => m.dispose())
    v.trail.removeFromParent()
    v.trail.geometry.dispose()
    v.trailMaterial.dispose()
  }
}

/** In-place separable Gaussian blur of an nx x ny grid (sigma in cells). */
function blur2d(grid: Float32Array, nx: number, ny: number, sigma: number): void {
  const r = Math.ceil(3 * sigma)
  const k = Array.from({ length: 2 * r + 1 }, (_, i) => Math.exp(-0.5 * ((i - r) / sigma) ** 2))
  const sum = k.reduce((a, b) => a + b, 0)
  for (let i = 0; i < k.length; i++) k[i] /= sum
  const tmp = new Float32Array(grid.length)
  for (let y = 0; y < ny; y++) {
    for (let x = 0; x < nx; x++) {
      let acc = 0
      for (let j = -r; j <= r; j++) {
        const xx = x + j
        if (xx >= 0 && xx < nx) acc += grid[y * nx + xx] * k[j + r]
      }
      tmp[y * nx + x] = acc
    }
  }
  for (let y = 0; y < ny; y++) {
    for (let x = 0; x < nx; x++) {
      let acc = 0
      for (let j = -r; j <= r; j++) {
        const yy = y + j
        if (yy >= 0 && yy < ny) acc += tmp[yy * nx + x] * k[j + r]
      }
      grid[y * nx + x] = acc
    }
  }
}
