import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

// On-demand Android live stream + touch control via /api/android/live (dynamic wm size).
export function useAndroidPreview(allowed) {
  const enabled = ref(false)
  const frame = ref('')
  const model = ref('')
  const message = ref('')
  const control = ref(false)
  const operable = ref(false)
  const route = ref('')
  const macRoute = ref('')
  const clear = ref(false)
  const fps = ref(null)
  const rtt = ref(null)
  const width = ref(0)
  const height = ref(0)

  const macLabel = computed(() =>
    macRoute.value === 'jump' ? '远程中转' : macRoute.value === 'lan' ? '局域网直连' : ''
  )
  const stats = computed(() =>
    [
      route.value === 'USB' ? 'USB' : route.value === 'TCP' ? '无线' : '真机',
      width.value && height.value ? `${width.value}×${height.value}` : '',
      fps.value === null ? '' : fps.value ? `${fps.value} 帧/秒` : '静止',
      rtt.value === null ? '' : `往返 ${rtt.value} ms`,
    ]
      .filter(Boolean)
      .join(' · ')
  )

  let socket = null
  let beat = null
  let pointer = null
  let point = null
  let movedAt = 0
  let wheelTimer = null
  let frameCount = 0
  let fpsTimer = null
  const echoes = []

  function send(msg) {
    if (socket?.readyState !== WebSocket.OPEN) return
    if (msg === 'ping' || msg === 'arm' || msg === 'disarm') echoes.push(performance.now())
    socket.send(msg)
  }

  function release() {
    if (point) send(`3:${point[0]}:${point[1]}`)
    point = null
    pointer = null
    clearTimeout(wheelTimer)
  }

  function arm(on) {
    release()
    control.value = Boolean(on && operable.value && width.value && height.value)
    send(control.value ? 'arm' : 'disarm')
  }

  function locate(e, clamp = false) {
    const img = e.currentTarget
    const box = img.getBoundingClientRect()
    const { naturalWidth: w, naturalHeight: h } = img
    if (!w || !h || !width.value || !height.value || !box.width || !box.height) return null
    const scale = Math.min(box.width / w, box.height / h)
    const x = (e.clientX - box.left - (box.width - scale * w) / 2) / scale
    const y = (e.clientY - box.top - (box.height - scale * h) / 2) / scale
    if (!clamp && (x < 0 || x >= w || y < 0 || y >= h)) return null
    return [
      Math.min(width.value - 1, Math.max(0, Math.floor((x * width.value) / w))),
      Math.min(height.value - 1, Math.max(0, Math.floor((y * height.value) / h))),
    ]
  }

  function down(e) {
    if (!control.value || e.button !== 0 || !e.isPrimary || point) return
    const next = locate(e)
    if (!next) return
    e.preventDefault()
    pointer = e.pointerId
    e.currentTarget.setPointerCapture(pointer)
    point = next
    send(`1:${point[0]}:${point[1]}`)
    movedAt = 0
  }

  function move(e) {
    if (!control.value || e.pointerId !== pointer || performance.now() - movedAt < 35) return
    const next = locate(e, true)
    if (!next || (next[0] === point[0] && next[1] === point[1])) return
    point = next
    send(`2:${point[0]}:${point[1]}`)
    movedAt = performance.now()
  }

  function up(e) {
    if (e.pointerId !== pointer) return
    const last = locate(e, true)
    if (last && (last[0] !== point[0] || last[1] !== point[1])) {
      point = last
      send(`2:${point[0]}:${point[1]}`)
    }
    release()
  }

  function wheel(e) {
    if (!control.value || !e.deltaY || !locate(e) || point) return
    e.preventDefault()
    const cx = Math.round(width.value / 2)
    const cy = Math.round(height.value / 2)
    const dir = Math.sign(e.deltaY)
    point = [cx, Math.round(cy * (1 + dir * 0.22))]
    send(`1:${point[0]}:${point[1]}`)
    let step = 0
    function swipe() {
      if (!point || !control.value) return
      if (++step > 6) return release()
      point = [cx, Math.round(cy * (1 + dir * 0.22 * (1 - step / 3)))]
      send(`2:${point[0]}:${point[1]}`)
      wheelTimer = setTimeout(swipe, 28)
    }
    wheelTimer = setTimeout(swipe, 28)
  }

  const mouse = {
    pointerdown: down,
    pointermove: move,
    pointerup: up,
    lostpointercapture: release,
    pointercancel: release,
    wheel,
    dragstart: e => e.preventDefault(),
  }

  function clearFrame() {
    if (frame.value) URL.revokeObjectURL(frame.value)
    frame.value = ''
  }

  function closeSocket() {
    clearInterval(beat)
    clearInterval(fpsTimer)
    beat = null
    fpsTimer = null
    release()
    echoes.length = 0
    fps.value = null
    rtt.value = null
    operable.value = false
    control.value = false
    if (socket) {
      socket.close()
      socket = null
    }
  }

  function stop() {
    enabled.value = false
    closeSocket()
    clearFrame()
    message.value = ''
  }

  function start() {
    if (!allowed.value) {
      message.value = '未配置安卓真机投屏'
      return
    }
    closeSocket()
    enabled.value = true
    message.value = '正在连接安卓真机…'
    const proto = location.protocol === 'https:' ? 'wss' : 'ws'
    const q = clear.value ? 'clear' : 'smooth'
    const ws = new WebSocket(`${proto}://${location.host}/api/android/live?progress=1&quality=${q}`)
    ws.binaryType = 'arraybuffer'
    socket = ws
    frameCount = 0

    ws.onopen = () => {
      // Wait for metadata JSON before starting heartbeat pings (backend treats pre-meta messages as disconnect on older builds).
    }

    ws.onmessage = e => {
      if (ws !== socket) return
      if (typeof e.data === 'string') {
        const meta = JSON.parse(e.data)
        if (meta.connecting) {
          message.value =
            meta.connecting === 'jump'
              ? '正在通过远程中转连接 Mac mini…'
              : meta.connecting === 'phone'
                ? '已连接 Mac mini，正在连接手机…'
                : '正在通过局域网连接 Mac mini…'
          return
        }
        model.value = meta.model || 'Android'
        route.value = meta.transport || ''
        macRoute.value = meta.macRoute || ''
        width.value = meta.width || 0
        height.value = meta.height || 0
        operable.value = Boolean(width.value && height.value)
        message.value = ''
        if (!beat) {
          send('ping')
          beat = setInterval(() => send('ping'), 2000)
          fpsTimer = setInterval(() => {
            fps.value = frameCount
            frameCount = 0
          }, 1000)
        }
        return
      }
      if (e.data.byteLength === 0 && echoes.length) {
        rtt.value = Math.round(performance.now() - echoes.shift())
        return
      }
      if (e.data.byteLength === 1) return
      const blob = new Blob([e.data], { type: 'image/jpeg' })
      const url = URL.createObjectURL(blob)
      const prev = frame.value
      frame.value = url
      if (prev) URL.revokeObjectURL(prev)
      frameCount += 1
      message.value = ''
    }

    ws.onclose = e => {
      if (ws !== socket) return
      closeSocket()
      if (enabled.value) {
        enabled.value = false
        message.value = e.reason ? `投屏已断开（${e.reason}）` : '投屏连接已关闭'
      }
    }
    ws.onerror = () => {
      if (ws === socket) message.value = '无法建立安卓实时投屏连接'
    }
  }

  function quality() {
    clear.value = !clear.value
    if (enabled.value) start()
  }

  watch(allowed, ok => { if (!ok) stop() }, { flush: 'sync' })
  onMounted(() => window.addEventListener('blur', release))
  onBeforeUnmount(() => {
    window.removeEventListener('blur', release)
    stop()
  })

  return {
    enabled,
    frame,
    model,
    message,
    control,
    operable,
    clear,
    quality,
    arm,
    start,
    stop,
    mouse,
    stats,
    macLabel,
  }
}
