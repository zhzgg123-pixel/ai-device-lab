import { computed, ref, watch, onBeforeUnmount, onMounted } from 'vue'

// The live connection belongs to this visible workbench only.
export function useHarmonyPreview(allowed) {
  const enabled = ref(false), frame = ref(''), model = ref(''), received = ref('')
  const message = ref(''), broken = ref(false), zoom = ref(null)
  let current, tick, stale, attempts = 0, retryLiveAt = 0
  const live = ref(false), control = ref(false), operable = ref(false), fallback = ref(false), clear = ref(false)
  const route = ref(''), fps = ref(null), rtt = ref(null)
  const macRoute = ref('')
  const macLabel = computed(() => macRoute.value === 'jump' ? '远程中转' :
    macRoute.value === 'lan' ? '局域网直连' : '')
  const stats = computed(() => [
    route.value === 'USB' ? 'USB' : route.value === 'TCP' ? '无线' : '真机',
    fps.value === null ? '' : fps.value ? fps.value + ' 帧/秒' : '静止',
    rtt.value === null ? '' : '往返 ' + rtt.value + ' ms',
  ].filter(Boolean).join(' · '))
  let socket, beat, first, pointer, point, movedAt = 0, wheelTimer
  const echoes = []
  function send(s) {
    if (socket?.readyState !== WebSocket.OPEN) return
    // The bridge acknowledges ping, arm and disarm with an empty packet.
    if (s === 'ping' || s === 'arm' || s === 'disarm') echoes.push(performance.now())
    socket.send(s)
  }
  function release() {
    if (point) send('3:' + point.join(':'))
    point = pointer = null
    clearTimeout(wheelTimer)
  }
  function arm(on) {
    release()
    control.value = !!on && operable.value && live.value
    send(control.value ? 'arm' : 'disarm')
  }
  function deviceSize(w, h) {
    return w < h ? [1224, 2776] : [2776, 1224]
  }
  function locate(e, clamp = false) {
    const image = e.currentTarget
    const box = image.getBoundingClientRect()
    const { naturalWidth: w, naturalHeight: h } = image
    if (!w || !h || !box.width || !box.height) return
    const scale = Math.min(box.width / w, box.height / h)
    let x = (e.clientX - box.left - (box.width - scale*w)/2) / scale
    let y = (e.clientY - box.top - (box.height - scale*h)/2) / scale
    if (!clamp && (x < 0 || x >= w || y < 0 || y >= h)) return
    const [width, height] = deviceSize(w, h)
    return [Math.min(width-1, Math.max(0, Math.floor(x*width/w))),
      Math.min(height-1, Math.max(0, Math.floor(y*height/h)))]
  }
  function down(e) {
    if (!control.value || e.button !== 0 || !e.isPrimary || point) return
    const next = locate(e)
    if (!next) return
    e.preventDefault()
    pointer = e.pointerId
    e.currentTarget.setPointerCapture(pointer)
    point = next
    send('1:' + point.join(':'))
    movedAt = 0
  }
  function move(e) {
    if (!control.value || e.pointerId !== pointer || performance.now() - movedAt < 32) return
    const next = locate(e, true)
    if (!next || String(next) === String(point)) return
    point = next
    send('2:' + point.join(':'))
    movedAt = performance.now()
  }
  function up(e) {
    if (e.pointerId !== pointer) return
    const last = locate(e, true)
    if (last && String(last) !== String(point)) {
      point = last
      send('2:' + point.join(':'))
    }
    release()
  }
  function wheel(e) {
    if (!control.value || !e.deltaY || !locate(e)) return
    e.preventDefault()
    if (point) return
    const [x,y] = deviceSize(e.currentTarget.naturalWidth, e.currentTarget.naturalHeight).map(n => n / 2)
    const dir = Math.sign(e.deltaY)
    point = [x, Math.round(y * (1 + dir * .23))]
    send('1:' + point.join(':'))
    let step = 0
    function swipe() {
      if (!point || !control.value) return
      if (++step > 8) return release()
      point = [x, Math.round(y * (1 + dir * .23 * (1 - step/4)))]
      send('2:' + point.join(':'))
      wheelTimer = setTimeout(swipe, 24)
    }
    wheelTimer = setTimeout(swipe, 24)
  }
  const mouse = { pointerdown: down, pointermove: move, pointerup: up, lostpointercapture: release,
    pointercancel: release, wheel, dragstart: e => e.preventDefault() }

  function dropLive() {
    clearInterval(beat)
    clearTimeout(first)
    release()
    echoes.length = 0
    fps.value = rtt.value = null
    live.value = control.value = operable.value = false
    socket?.close()
    socket = null
  }
  function present(url) {
    const previous = frame.value
    frame.value = url
    if (previous) URL.revokeObjectURL(previous)
    received.value = new Date().toLocaleTimeString('zh-CN', { hourCycle: 'h23', timeZone: 'Asia/Shanghai' })
    message.value = ''
    attempts = 0
  }
  function openLive() {
    if (!enabled.value || document.hidden || !allowed.value) return
    fallback.value = false
    const ws = (socket = new WebSocket('ws://' + location.host + '/api/harmony/live?progress=1' + (clear.value ? '&quality=clear' : '')))
    let seen = performance.now(), decoding = false, pending = null
    let sampledAt, painted = 0
    // Allow both Mac routes and device setup. Once authenticated, require a prompt first frame.
    first = setTimeout(() => ws.close(), 72000)
    async function paint() {
      decoding = true
      try {
        while (pending && ws === socket) {
          const blob = pending
          pending = null
          const image = new Image()
          const url = URL.createObjectURL(blob)
          image.src = url
          try { await image.decode() } catch (err) { URL.revokeObjectURL(url); throw err }
          if (ws !== socket) { URL.revokeObjectURL(url); return }
          const [a,b] = [image.naturalWidth, image.naturalHeight].sort((x,y)=>x-y)
          clearTimeout(first)
          live.value = true
          painted++
          operable.value = ['306x694', '459x1041', '612x1388'].includes(a + 'x' + b)
          if (!operable.value && control.value) arm(false)
          present(url)
        }
      } catch { ws.close() }
      finally { decoding = false }
    }
    ws.onmessage = (e) => {
      if (ws !== socket) return
      seen = performance.now()
      if (typeof e.data === 'string') {
        const info = JSON.parse(e.data)
        if (info.connecting) {
          message.value = info.connecting === 'jump' ? '正在通过远程中转连接 Mac mini' :
            info.connecting === 'phone' ? '已连接 Mac mini，正在连接手机' : '正在通过局域网连接 Mac mini'
          return
        }
        clearTimeout(first)
        const remote = info.macRoute === 'jump'
        const heartbeatLimit = remote ? 13000 : 4300
        first = setTimeout(() => ws.close(), remote ? 16000 : 9500)
        macRoute.value = info.macRoute
        model.value = info.model
        route.value = info.transport
        sampledAt = seen
        send('ping')
        beat = setInterval(() => {
          const now = performance.now()
          if (now - seen > heartbeatLimit || now - echoes[0] > heartbeatLimit) {
            clearFrame()
            ws.close()
            return
          }
          fps.value = painted ? Math.max(1, Math.round(1000 * painted / (now - sampledAt))) : 0
          sampledAt = now
          painted = 0
          send('ping')
        }, 1100)
      } else if (!e.data.size && echoes.length) {
        rtt.value = Math.round(seen - echoes.shift())
      } else if (e.data.size > 1) {
        pending = e.data
        if (!decoding) paint()
      }
    }
    ws.onclose = (event) => {
      if (ws !== socket) return
      dropLive()
      clearFrame()
      if (event.code === 1008 || event.reason === 'PIN' || event.reason === 'TOOL') {
        message.value = event.code === 1008 ? '请重新登录本机工作台' :
          event.reason === 'PIN' ? '请先绑定鸿蒙测试机' : 'Mac mini 上未找到调试工具'
        broken.value = true
        return
      }
      attempts++
      const delay = Math.min(15000, 1200 * 2 ** Math.min(4, attempts - 1))
      if (event.code === 1013) {
        message.value = attempts === 1 ? '正在等待上次投屏结束' : '其他窗口正在投屏，稍后自动重试'
        tick = setTimeout(openLive, delay)
        return
      }
      if (event.reason === 'MISSING' || event.reason === 'LINK' || attempts < 2) {
        message.value = event.reason === 'MISSING' ? '未发现已绑定的手机，正在重试 USB 和无线连接' :
          event.reason === 'LINK' ? '正在重新连接 Mac mini' : '投屏中断，正在重新连接'
        tick = setTimeout(openLive, delay)
      } else {
        fallback.value = true
        retryLiveAt = performance.now() + 20000
        message.value = '正在切换到截图预览'
        next()
      }
    }
  }

  function clearFrame() {
    clearTimeout(stale)
    if (frame.value) URL.revokeObjectURL(frame.value)
    frame.value = ''
    received.value = ''
    route.value = ''
    macRoute.value = ''
  }
  function cancel() {
    dropLive()
    clearTimeout(tick)
    current?.abort()
    current = null
    clearFrame()
  }
  function stop() {
    enabled.value = false
    zoom.value?.close()
    cancel()
    clear.value = false
  }
  function quality() {
    clear.value = !clear.value
    start()
  }
  function start() {
    if (!allowed.value) return
    cancel()
    enabled.value = true
    model.value = ''
    broken.value = false
    attempts = 0
    message.value = '正在连接 Mac mini'
    fallback.value = false
    if (!document.hidden) openLive()
  }
  async function next() {
    const ctrl = (current = new AbortController())
    const timeout = setTimeout(() => ctrl.abort(), 72000)
    let wait = 65
    try {
      const res = await fetch('/api/harmony/preview', {
        method: 'POST', headers: { 'X-Lab': '1' }, cache: 'no-store', signal: ctrl.signal,
      })
      if (ctrl !== current) return
      if (res.status === 204) {
        wait = 550
        return
      }
      if (!res.ok) {
        if (res.status === 401 || res.status === 403) return stop()
        throw new Error()
      }
      if (res.headers.get('content-type') !== 'image/jpeg') {
        const failure = await res.json()
        if (ctrl !== current) return
        if (failure.code === 'PIN' || failure.code === 'TOOL') broken.value = true
        throw new Error(failure.reason)
      }
      const image = await res.blob()
      if (ctrl !== current) return
      present(URL.createObjectURL(image))
      model.value = res.headers.get('x-device-model')
      route.value = res.headers.get('x-device-transport')
      macRoute.value = res.headers.get('x-mac-route')
      clearTimeout(stale)
      stale = setTimeout(() => {
        clearFrame()
        message.value = '画面更新超时，正在重连'
      }, 4500)
    } catch (err) {
      if (ctrl !== current) return
      clearFrame()
      message.value = err.message && err.name === 'Error' ? err.message : '画面连接已中断'
      wait = Math.min(8000, 1600 * ++attempts)
    } finally {
      clearTimeout(timeout)
      if (ctrl === current && !broken.value) {
        tick = setTimeout(() => {
          if (performance.now() >= retryLiveAt || attempts >= 3) start()
          else next()
        }, wait)
      }
    }
  }
  function visible() {
    if (!enabled.value) return
    if (document.hidden) {
      cancel()
      message.value = '预览已暂停'
    } else start()
  }
  watch(allowed, (ok) => { if (!ok) stop() }, { flush: 'sync' })
  onMounted(() => {
    document.addEventListener('visibilitychange', visible)
    window.addEventListener('blur', release)
  })
  onBeforeUnmount(() => {
    document.removeEventListener('visibilitychange', visible)
    window.removeEventListener('blur', release)
    stop()
  })
  return { enabled, frame, model, received, message, broken, zoom, start, stop, live, control, arm, mouse,
    operable, fallback, clear, quality, stats, macLabel }
}
