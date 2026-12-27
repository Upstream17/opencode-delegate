import { Plugin } from "@opencode/plugin/tui"
import { readFile, writeFile, rename, mkdir } from "node:fs/promises"
import path from "node:path"

interface DelegationInfo {
  turn_id: string
  session_id: string
  task?: string
  title?: string
  pid?: number
  started_at_ms?: number
  active?: boolean
}

const NEON_STOPS: ReadonlyArray<readonly [number, number, number]> = [
  [0, 240, 255],    // electric cyan
  [59, 130, 246],   // vivid blue
  [168, 85, 247],   // neon violet
  [244, 63, 158],   // magenta glow
]

function sampleNeonRGB(u: number): readonly [number, number, number] {
  const wrapped = ((u % 1) + 1) % 1
  const scaled = wrapped * NEON_STOPS.length
  const idx = Math.floor(scaled) % NEON_STOPS.length
  const next = (idx + 1) % NEON_STOPS.length
  const frac = scaled - Math.floor(scaled)
  const a = NEON_STOPS[idx]
  const b = NEON_STOPS[next]
  const pulse = 0.78 + 0.22 * Math.cos(Math.PI * 2 * ((wrapped * 2) % 1))
  return [
    Math.min(255, Math.round((a[0] + (b[0] - a[0]) * frac) * pulse)),
    Math.min(255, Math.round((a[1] + (b[1] - a[1]) * frac) * pulse)),
    Math.min(255, Math.round((a[2] + (b[2] - a[2]) * frac) * pulse)),
  ]
}

function pidAlive(pid: unknown): boolean {
  if (typeof pid !== "number" || pid <= 0) return false
  try {
    process.kill(pid, 0)
    return true
  } catch (error: any) {
    return error?.code === "EPERM"
  }
}

function formatElapsed(startedAtMs: number | undefined): string {
  if (!startedAtMs || !Number.isFinite(startedAtMs)) return "00:00"
  const total = Math.max(0, Math.floor((Date.now() - startedAtMs) / 1000))
  const mins = String(Math.floor(total / 60)).padStart(2, "0")
  const secs = String(total % 60).padStart(2, "0")
  return `${mins}:${secs}`
}

// Only the managed viewer receives these env vars. No listener, credentials or global config.
export default Plugin.define({
  id: "codex.delegate.bridge",
  setup(context: any) {
    const directory = process.env.OC_DELEGATE_BRIDGE
    const token = process.env.OC_DELEGATE_BRIDGE_TOKEN
    const workspace = process.env.OC_DELEGATE_BRIDGE_WORKSPACE
    if (!directory || !token || !workspace) return

    let stopped = false
    let busy = false
    let lastID = ""
    let lastHeartbeat = 0
    let activeDelegation: DelegationInfo | null = null
    const confirmedTurns = new Map<string, string>()

    const normalize = (value: string) => {
      const resolved = path.resolve(value)
      return process.platform === "win32" ? resolved.toLowerCase() : resolved
    }

    async function atomic(name: string, value: unknown) {
      const target = path.join(directory!, name)
      const temp = target + "." + process.pid + ".tmp"
      await writeFile(temp, JSON.stringify(value), "utf8")
      for (let attempt = 0; ; attempt++) {
        try { await rename(temp, target); break }
        catch (error: any) {
          if (attempt >= 50 || !["EPERM", "EACCES", "EBUSY"].includes(error?.code)) throw error
          await new Promise((resolve) => setTimeout(resolve, 20))
        }
      }
    }

    function activeSession(): string | undefined {
      const tabs = context.ui.tabs
      if (tabs.enabled()) return tabs.list().find((tab: any) => tab.active)?.sessionID
      return context.ui.router.current()?.sessionID
    }

    // --- AI-Control Flowing Neon Border & Human Takeover Overlay ---
    let overlayReady = false
    let overlayVisible = false
    let overlayFrames = 0
    let overlayError: string | null = null
    let animTimer: ReturnType<typeof setInterval> | null = null
    let phase = 0
    let core: any = null
    let topBar: any = null
    let bottomBar: any = null
    let leftBar: any = null
    let rightBar: any = null
    let pill: any = null
    let lastW = 0
    let lastH = 0
    let lastTopY = -1
    let lastBottomY = -1
    let lastPillW = 0
    let keyListener: ((key: any) => void) | null = null
    let resizeListener: (() => void) | null = null

    const takingOver = new Set<string>()

    async function triggerTakeover() {
      const info = activeDelegation
      const sid = info?.session_id
      if (!info || !sid || sid !== activeSession() || takingOver.has(sid)) return
      if (confirmedTurns.get(sid) === info.turn_id) return
      takingOver.add(sid)
      const name = `takeover-${sid}-${info.turn_id}.json`
      const mark = (state: string) => atomic(name, { session_id: sid, turn_id: info.turn_id, state })
      let timer: ReturnType<typeof setTimeout> | undefined
      let pending = false
      let confirmed = false
      try {
        const session = context.client?.session
        const interrupt = session?.interrupt ?? session?.abort
        if (!info.turn_id || typeof interrupt !== "function") throw new Error("Interrupt unavailable")
        await mark("pending")
        pending = true
        const current = JSON.parse(await readFile(path.join(directory!, `delegation-${sid}.json`), "utf8"))
        if (current.turn_id !== info.turn_id || sid !== activeSession()) throw new Error("Turn changed")
        const reply: any = await Promise.race([
          interrupt.call(session, { sessionID: sid }),
          new Promise((_, reject) => {
            timer = setTimeout(() => reject(new Error("Interrupt timed out")), 10000)
          }),
        ])
        // OpenCode 2.x interrupt returns { interrupted }. Older abort returns a boolean.
        const data = reply?.data ?? reply
        if (reply?.error || reply?.response?.ok === false || !(data === true || data?.interrupted === true)) {
          throw new Error("Interrupt not acknowledged")
        }
        await mark("confirmed")
        confirmed = true
      } catch (error) {
        if (pending) await mark("failed").catch(() => {})
        console.error("codex.delegate.bridge takeover:", String(error))
      } finally {
        clearTimeout(timer)
        takingOver.delete(sid)
      }
      if (confirmed) {
        confirmedTurns.set(sid, info.turn_id)
        if (activeDelegation?.turn_id === info.turn_id) {
          activeDelegation = null
          setOverlayVisible(false)
        }
      }
      try {
        context.ui?.toast?.show?.({
          title: confirmed ? "Human Takeover" : "Takeover unconfirmed",
          message: confirmed ? `Interrupt acknowledged for ${info.task ?? sid}.`
                             : "AI may still be running. Check the session before retrying.",
          variant: confirmed ? "success" : "error",
          duration: 5000,
        })
      } catch {}
    }

    function termSize(): readonly [number, number] {
      const w = Math.max(20, Number(context.renderer?.terminalWidth || context.renderer?.width || 80))
      const h = Math.max(6, Number(context.renderer?.terminalHeight || context.renderer?.height || 24))
      return [w, h]
    }

    function resizeNode(node: any, width: number, height: number) {
      if (!node) return
      if (typeof node.resize === "function") {
        node.resize(width, height)
      } else {
        node.width = width
        node.height = height
        node.frameBuffer?.resize?.(width, height)
      }
    }

    function frameBounds(): readonly [number, number, number, number] {
      const [w, h] = termSize()
      const hasTabs = Boolean(context.ui?.tabs?.enabled?.())
      const topY = hasTabs && h >= 8 ? 1 : 0
      const bottomY = h >= 10 ? h - 2 : h - 1
      return [w, h, topY, bottomY]
    }

    function syncOverlayGeometry(pillWidth: number) {
      if (!overlayReady) return
      const [w, h, topY, bottomY] = frameBounds()
      const sideH = Math.max(1, bottomY - topY - 1)
      const pw = Math.min(Math.max(12, pillWidth), Math.max(12, w - 4))
      const pillLeft = Math.max(1, w - pw - 2)
      if (w !== lastW || h !== lastH || topY !== lastTopY || bottomY !== lastBottomY) {
        resizeNode(topBar, w, 1)
        topBar.top = topY
        topBar.left = 0
        resizeNode(bottomBar, w, 1)
        bottomBar.top = bottomY
        bottomBar.left = 0
        resizeNode(leftBar, 1, sideH)
        leftBar.top = topY + 1
        leftBar.left = 0
        resizeNode(rightBar, 1, sideH)
        rightBar.top = topY + 1
        rightBar.left = w - 1
        lastW = w
        lastH = h
        lastTopY = topY
        lastBottomY = bottomY
      }
      if (pw !== lastPillW || pill.left !== pillLeft || pill.top !== topY) {
        resizeNode(pill, pw, 1)
        pill.top = topY
        pill.left = pillLeft
        lastPillW = pw
      }
    }

    function drawFrame() {
      if (!overlayReady || !overlayVisible || !activeDelegation || stopped) return
      try {
        const [w, _h, topY, bottomY] = frameBounds()
        const elapsed = formatElapsed(activeDelegation.started_at_ms)
        const statusSeg = ` * AI CONTROL ${elapsed} `
        const buttonSeg = " [ STOP & TAKE OVER Alt+T ] "
        const fullText = w >= 58 ? statusSeg + buttonSeg : " [ STOP & TAKE OVER Alt+T ] "
        syncOverlayGeometry(fullText.length)

        const transparent = core.RGBA.fromInts(0, 0, 0, 0)
        const sideH = Math.max(1, bottomY - topY - 1)
        const perimeter = Math.max(1, 2 * w + 2 * sideH)
        const bold = core.TextAttributes?.BOLD ?? 1

        const colorAt = (step: number) => {
          const [r, g, b] = sampleNeonRGB(step / perimeter - phase)
          return core.RGBA.fromInts(r, g, b, 255)
        }

        // Top edge: left -> right (step 0 .. w-1)
        const tBuf = topBar.frameBuffer
        for (let x = 0; x < w; x++) {
          const ch = x === 0 ? "┏" : x === w - 1 ? "┓" : "━"
          tBuf.setCell(x, 0, ch, colorAt(x), transparent, bold)
        }

        // Right edge: top -> bottom (step w .. w+sideH-1)
        const rBuf = rightBar.frameBuffer
        for (let y = 0; y < sideH; y++) {
          rBuf.setCell(0, y, "┃", colorAt(w + y), transparent, bold)
        }

        // Bottom edge: right -> left (step w+sideH .. 2w+sideH-1)
        const bBuf = bottomBar.frameBuffer
        for (let x = 0; x < w; x++) {
          const ch = x === 0 ? "┗" : x === w - 1 ? "┛" : "━"
          const step = w + sideH + (w - 1 - x)
          bBuf.setCell(x, 0, ch, colorAt(step), transparent, bold)
        }

        // Left edge: bottom -> top (step 2w+sideH .. perimeter-1)
        const lBuf = leftBar.frameBuffer
        for (let y = 0; y < sideH; y++) {
          const step = 2 * w + sideH + (sideH - 1 - y)
          lBuf.setCell(0, y, "┃", colorAt(step), transparent, bold)
        }

        // Top-right clickable Take Over pill
        const pBuf = pill.frameBuffer
        const pw = lastPillW
        const pillBg = core.RGBA.fromInts(15, 23, 42, 255)
        const [cr, cg, cb] = sampleNeonRGB(-phase)
        const statusFg = core.RGBA.fromInts(
          Math.min(255, Math.round(140 + cr * 0.45)),
          Math.min(255, Math.round(180 + cg * 0.3)),
          255,
          255,
        )
        const btnPulse = 0.88 + 0.12 * Math.sin(phase * Math.PI * 4)
        const btnBg = core.RGBA.fromInts(
          Math.min(255, Math.round(195 * btnPulse)),
          Math.min(255, Math.round(45 * btnPulse)),
          Math.min(255, Math.round(75 * btnPulse)),
          255,
        )
        const btnFg = core.RGBA.fromInts(255, 255, 255, 255)

        pBuf.fillRect(0, 0, pw, 1, pillBg)
        if (w >= 58 && pw >= statusSeg.length + buttonSeg.length) {
          pBuf.drawText(statusSeg, 0, 0, statusFg, pillBg, bold)
          pBuf.fillRect(statusSeg.length, 0, buttonSeg.length, 1, btnBg)
          pBuf.drawText(buttonSeg, statusSeg.length, 0, btnFg, btnBg, bold)
        } else {
          const compact = fullText.slice(0, pw)
          pBuf.fillRect(0, 0, compact.length, 1, btnBg)
          pBuf.drawText(compact, 0, 0, btnFg, btnBg, bold)
        }

        phase = (phase + 0.025) % 1
        overlayFrames += 1
        overlayError = null
        context.renderer?.requestRender?.()
      } catch (error) {
        overlayError = String(error)
        console.error("codex.delegate.bridge drawFrame:", overlayError)
      }
    }

    function setOverlayVisible(visible: boolean) {
      if (!overlayReady) return
      if (overlayVisible === visible) return
      overlayVisible = visible
      for (const node of [topBar, bottomBar, leftBar, rightBar, pill]) {
        if (node) node.visible = visible
      }
      if (visible) {
        drawFrame()
        if (!animTimer) {
          animTimer = setInterval(() => { drawFrame() }, 80)
        }
      } else {
        if (animTimer) {
          clearInterval(animTimer)
          animTimer = null
        }
        context.renderer?.requestRender?.()
      }
    }

    async function initOverlay() {
      try {
        core = await import("@opentui/core")
        if (stopped) return
        const renderer = context.renderer
        if (renderer?.root && core?.FrameBufferRenderable && core?.RGBA) {
          const makeBar = (id: string, width: number, height: number, top: number, left: number, zIndex: number) =>
            new core.FrameBufferRenderable(renderer, {
              id, width, height, position: "absolute", top, left, zIndex, visible: false,
            })
          const [w, _h, topY, bottomY] = frameBounds()
          const sideH = Math.max(1, bottomY - topY - 1)
          topBar = makeBar("oc-delegate-glow-top", w, 1, topY, 0, 9998)
          bottomBar = makeBar("oc-delegate-glow-bottom", w, 1, bottomY, 0, 9998)
          leftBar = makeBar("oc-delegate-glow-left", 1, sideH, topY + 1, 0, 9998)
          rightBar = makeBar("oc-delegate-glow-right", 1, sideH, topY + 1, w - 1, 9998)
          pill = makeBar("oc-delegate-takeover-pill", 42, 1, topY, Math.max(1, w - 44), 9999)
          pill.onMouseDown = (event: any) => {
            event?.stopPropagation?.()
            event?.preventDefault?.()
            void triggerTakeover()
          }
          for (const node of [topBar, bottomBar, leftBar, rightBar, pill]) {
            renderer.root.add(node)
          }
          resizeListener = () => {
            lastW = 0
            lastH = 0
            if (overlayVisible) drawFrame()
          }
          renderer.on?.("resize", resizeListener)
          keyListener = (key: any) => {
            if (!overlayVisible || !activeDelegation) return
            const isAlt = Boolean(key?.meta || key?.option)
            const name = String(key?.name || "").toLowerCase()
            if (isAlt && name === "t") {
              key?.preventDefault?.()
              void triggerTakeover()
            }
          }
          renderer.keyInput?.on?.("keypress", keyListener)
          overlayReady = true
          if (activeDelegation) setOverlayVisible(true)
        } else {
          overlayError = "renderer.root or @opentui/core FrameBufferRenderable unavailable"
        }
      } catch (error) {
        overlayError = String(error)
        console.error("codex.delegate.bridge overlay init:", overlayError)
      }
    }
    void initOverlay()

    async function refreshDelegationState() {
      const sid = activeSession()
      if (!sid) {
        activeDelegation = null
        setOverlayVisible(false)
        return
      }
      try {
        const raw = await readFile(path.join(directory!, `delegation-${sid}.json`), "utf8")
        const info: DelegationInfo = JSON.parse(raw)
        if (info.active && info.session_id === sid && info.turn_id !== confirmedTurns.get(sid) && pidAlive(info.pid)) {
          activeDelegation = info
          setOverlayVisible(true)
          return
        }
      } catch {
        // No active delegation marker for this session.
      }
      activeDelegation = null
      setOverlayVisible(false)
    }

    async function tick() {
      if (busy || stopped) return
      busy = true
      try {
        await mkdir(directory!, { recursive: true })
        await refreshDelegationState()
        if (Date.now() - lastHeartbeat >= 2000) {
          await atomic("ready.json", {
            token, pid: process.pid, workspace, version: 2,
            active_session: activeSession(), tabs: context.ui.tabs.list(), heartbeat_at: Date.now(),
            overlay: { ready: overlayReady, visible: overlayVisible, frames: overlayFrames, error: overlayError },
          })
          lastHeartbeat = Date.now()
        }
        let request
        try { request = JSON.parse(await readFile(path.join(directory!, "request.json"), "utf8")) }
        catch { return }
        if (request.token !== token || request.id === lastID || typeof request.id !== "string") return
        if (normalize(request.workspace ?? "") !== normalize(workspace!)) return
        lastID = request.id
        try {
          if (!/^ses_[A-Za-z0-9]+$/.test(request.session_id)) throw new Error("Invalid session id")
          const currentLocation = context.location ?? context.data.location.default()
          if (currentLocation?.directory && normalize(currentLocation.directory) !== normalize(workspace!)) {
            throw new Error("Viewer moved to another workspace; request rejected")
          }
          if (request.action && request.action !== "select_tab") throw new Error("Unknown bridge action")
          await context.data.session.sync(request.session_id)
          if (!context.data.session.get(request.session_id)) throw new Error("Session not available in viewer")
          if (context.ui.tabs.enabled()) context.ui.tabs.focus(request.session_id)
          else context.ui.router.navigate({ type: "session", sessionID: request.session_id })
          // Solid navigation may settle on the next tick; acknowledge observed state, not the call.
          for (let i = 0; i < 30 && !stopped; i++) {
            if (activeSession() === request.session_id) break
            await new Promise((resolve) => setTimeout(resolve, 50))
          }
          await refreshDelegationState()
          const selected = activeSession()
          await atomic("reply.json", {
            id: request.id, token, pid: process.pid,
            ok: selected === request.session_id, active_session: selected,
            tabs: context.ui.tabs.list(), error: selected === request.session_id ? null : "Tab did not become active",
          })
        } catch (error) {
          await atomic("reply.json", {
            id: request.id, token, pid: process.pid, ok: false,
            error: String(error), active_session: activeSession(),
          })
        }
      } catch (error) {
        // stderr is the diagnostic channel; never write to the MCP wire.
        console.error("codex.delegate.bridge:", String(error))
      } finally { busy = false }
    }

    const timer = setInterval(() => { void tick() }, 200)
    void tick()
    return () => {
      stopped = true
      clearInterval(timer)
      if (animTimer) clearInterval(animTimer)
      if (resizeListener) context.renderer?.off?.("resize", resizeListener)
      if (keyListener) context.renderer?.keyInput?.off?.("keypress", keyListener)
      for (const node of [topBar, bottomBar, leftBar, rightBar, pill]) {
        try { node?.destroy?.() } catch {}
      }
    }
  },
})
