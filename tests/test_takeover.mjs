import assert from "node:assert/strict"
import { registerHooks } from "node:module"
import { mkdtempSync, readFileSync, writeFileSync, rmSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { setTimeout as delay } from "node:timers/promises"

// Run the actual TypeScript plugin under CI's Node 24 with a simulated renderer and SDK.
const mocks = {
  "@opencode/plugin/tui": "export const Plugin = { define: x => x }",
  "@opentui/core": `
    export const RGBA = { fromInts() {} }
    export class FrameBufferRenderable {
      frameBuffer = new Proxy({}, { get: () => () => {} })
    }`,
}
registerHooks({
  resolve(id, ctx, next) {
    if (!Object.hasOwn(mocks, id)) return next(id, ctx)
    return { url: "data:text/javascript," + encodeURIComponent(mocks[id]), shortCircuit: true }
  },
})
const { default: plugin } = await import("../bridge/tui.ts")
const dir = mkdtempSync(join(tmpdir(), "oc-tui-"))
const sid = "ses_test"
const marker = join(dir, "takeover-ses_test-abc.json")
Object.assign(process.env, {
  OC_DELEGATE_BRIDGE: dir, OC_DELEGATE_BRIDGE_TOKEN: "test", OC_DELEGATE_BRIDGE_WORKSPACE: dir,
})
writeFileSync(join(dir, "delegation-ses_test.json"), JSON.stringify({
  active: true, session_id: sid, turn_id: "abc", pid: process.pid, started_at_ms: Date.now(),
}))
let key, pill
const session = {}
const toasts = []
const stop = plugin.setup({
  client: { session },
  ui: { tabs: { enabled: () => true, list: () => [{ active: true, sessionID: sid }] },
        toast: { show: t => toasts.push(t) } },
  renderer: { root: { add: node => { if (node.onMouseDown) pill = node } },
              keyInput: { on: (_, callback) => { key = callback } } },
})
async function until(predicate) {
  for (let i = 0; i < 200; i++) {
    if (predicate()) return
    await delay(20)
  }
  assert.fail("Timed out waiting for bridge")
}
try {
  await until(() => pill?.visible)
  for (const interrupt of [undefined, async () => { throw Error("offline") },
                           async () => ({ data: { interrupted: false } }),
                           async () => ({ error: "denied" }), async () => ({ data: false })]) {
    session.interrupt = interrupt
    key({ meta: true, name: "t" })
    await until(() => toasts.length)
    assert.equal(toasts.shift().variant, "error")
    assert.equal(pill.visible, true)
    if (interrupt) assert.equal(JSON.parse(readFileSync(marker)).state, "failed")
  }
  let calls = 0
  session.interrupt = async ({ sessionID }) => {
    calls++
    assert.equal(sessionID, sid)
    assert.equal(JSON.parse(readFileSync(marker)).state, "pending")
    return { interrupted: true }
  }
  pill.onMouseDown()
  key({ meta: true, name: "t" })
  await until(() => toasts.length)
  assert.equal(calls, 1)
  assert.equal(toasts.shift().variant, "success")
  assert.equal(JSON.parse(readFileSync(marker)).state, "confirmed")
  assert.equal(pill.visible, false)
  writeFileSync(join(dir, "delegation-ses_test.json"), JSON.stringify({
    active: true, session_id: sid, turn_id: "def", pid: process.pid, started_at_ms: 1,
  }))
  await until(() => pill.visible)
  delete session.interrupt
  session.abort = async () => ({ data: true })
  key({ meta: true, name: "t" })
  await until(() => toasts.length)
  assert.equal(toasts.shift().variant, "success")
  console.log("PASS: takeover failure, retry, confirmation and duplicate suppression")
} finally {
  stop()
  rmSync(dir, { recursive: true, force: true })
}
