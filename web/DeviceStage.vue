<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  Apple,
  BatteryFull,
  Maximize2,
  Minimize2,
  PlugZap,
  Radio,
  RefreshCw,
  Server,
  Signal,
  Wifi,
} from '@lucide/vue'
import { useAndroidPreview } from './useAndroidPreview.js'
import { useHarmonyPreview } from './useHarmonyPreview.js'
import { verdictLabel } from './labels.js'

const props = defineProps({
  simulatedDevices: { type: Array, default: () => [] },
  physicalDevices: { type: Array, default: () => [] },
  activeTask: { type: Object, default: null },
  androidConfigured: { type: Boolean, default: false },
  harmonyConfigured: { type: Boolean, default: false },
  isLocalAdmin: { type: Boolean, default: false },
})
const emit = defineEmits(['open-pool', 'open-shot'])

const keys = ['android', 'harmony', 'ios']
const profiles = ['393 × 852', '375 × 812', '390 × 844']
const labelsMap = { android: 'Android', harmony: 'HarmonyOS', ios: 'iOS' }
const pos = [111, 320, 529]
const layers = [
  [13, '#152348', 4, 0.09],
  [11, '#555e78', 1.3, 0.48],
  [10, '#8890a6', 0, 0.95],
  [9, '#b7bdcb', -0.24, 1],
  [7.5, '#d8dce7', -0.6, 1],
  [5.2, '#f1f3fa', -1, 1],
  [2.8, '#fff', -1.45, 0.95],
  [1, '#fff', -1.7, 1],
]

const canvas = ref(null)
const scale = ref(0.8)
const wide = ref(false)
const zoom = ref(null)
const zoomTarget = ref('') // 'android' | 'harmony'
const stamp = ref('')

const mayAndroid = computed(() => props.androidConfigured && props.isLocalAdmin)
const mayHarmony = computed(() => props.harmonyConfigured && props.isLocalAdmin)

const androidCast = useAndroidPreview(mayAndroid)
const harmonyCast = useHarmonyPreview(mayHarmony)

const anyWatching = computed(() => androidCast.enabled.value || harmonyCast.enabled.value)
const compact = computed(() => wide.value)
watch(compact, measure, { flush: 'post' })

const activeCastObj = computed(() => {
  if (zoomTarget.value === 'android') return androidCast
  if (zoomTarget.value === 'harmony') return harmonyCast
  return null
})

function findEvidenceUrl(deviceKey) {
  const jobs = props.activeTask?.jobs || []
  const matching = jobs.filter(j => j.device === deviceKey)
  if (!matching.length) return ''
  const target =
    matching.find(j => j.verdict === 'FAIL') ||
    matching.find(j => j.verdict === 'BLOCKED') ||
    matching[matching.length - 1]
  const shot = (target.evidence || []).find(f => f.name === 'final.png')
  if (!shot || !target.id) return ''
  // delivery id is exposed via shot.delivery when present
  if (shot.delivery) return `/api/evidence/${shot.delivery}/${shot.name}`
  return ''
}

function findJobSummary(deviceKey) {
  const jobs = (props.activeTask?.jobs || []).filter(j => j.device === deviceKey)
  if (!jobs.length) return null
  return (
    jobs.find(j => j.verdict === 'FAIL') ||
    jobs.find(j => j.status === 'leased') ||
    jobs[jobs.length - 1]
  )
}

const display = computed(() =>
  keys.map((key, i) => {
    const isAndroidLive = key === 'android' && androidCast.enabled.value
    const isHarmonyLive = key === 'harmony' && harmonyCast.enabled.value
    const isCasting = isAndroidLive || isHarmonyLive
    const cast = isAndroidLive ? androidCast : isHarmonyLive ? harmonyCast : null
    if (isCasting) {
      return {
        key,
        label: labelsMap[key],
        phone: true,
        cast,
        live: Boolean(cast.frame.value),
        busy: false,
        verdict: '',
        photo: '',
        shown: cast.frame.value ? cast.stats.value : cast.message.value || '正在连接…',
      }
    }
    const sim = props.simulatedDevices.find(d => d.id === key)
    const live = Boolean(sim?.online)
    const job = findJobSummary(key)
    const busy = Boolean(job && job.status === 'leased')
    const photo = findEvidenceUrl(key)
    const shown = busy
      ? '执行中'
      : job
        ? job.verdict
        : !sim
          ? '未连接'
          : !live
            ? '离线'
            : profiles[i]
    return {
      key,
      label: labelsMap[key],
      phone: false,
      cast: null,
      live,
      busy,
      verdict: job?.verdict || '',
      photo,
      shown,
      canCast: (key === 'android' && mayAndroid.value) || (key === 'harmony' && mayHarmony.value),
    }
  })
)

const simOnlineCount = computed(() => props.simulatedDevices.filter(d => d.online).length)
const physicalCount = computed(() => props.physicalDevices.length)

const wirePaths = computed(() => [
  ...pos.map(
    (x, i) => `M${x} ${display.value[i].live || display.value[i].phone ? 438 : 463} C${x} 505 ${210 + i * 110} 463 ${210 + i * 110} 525`
  ),
  'M320 548V612',
])

function measure() {
  if (!canvas.value) return
  scale.value = Math.max(
    0.2,
    Math.min(
      (canvas.value.clientWidth - 20) / 640,
      (canvas.value.clientHeight - 10) / (compact.value ? 455 : 714),
      1.35
    )
  )
}

function updateClock() {
  stamp.value = new Date().toLocaleTimeString('zh-CN', {
    hourCycle: 'h23',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function startCast(key) {
  if (key === 'android') {
    zoomTarget.value = 'android'
    androidCast.start()
  } else if (key === 'harmony') {
    zoomTarget.value = 'harmony'
    harmonyCast.start()
  }
}

function stopCast(key) {
  if (key === 'android') androidCast.stop()
  if (key === 'harmony') harmonyCast.stop()
  if (zoomTarget.value === key && zoom.value?.open) zoom.value.close()
}

function openPhone(row) {
  if (row.phone) {
    if (row.cast?.control?.value) return
    zoomTarget.value = row.key
    zoom.value?.showModal()
    return
  }
  if (row.photo) {
    emit('open-shot', { url: row.photo, title: `${row.label} · ${row.verdict || 'Screenshot'}` })
    return
  }
  if (row.canCast) {
    startCast(row.key)
  } else {
    emit('open-pool')
  }
}

function onZoomClose() {
  if (zoomTarget.value === 'android') androidCast.arm(false)
  if (zoomTarget.value === 'harmony') harmonyCast.arm(false)
}

let ro, timer
onMounted(() => {
  ro = new ResizeObserver(measure)
  if (canvas.value) ro.observe(canvas.value)
  updateClock()
  timer = setInterval(updateClock, 15000)
})
onBeforeUnmount(() => {
  ro?.disconnect()
  clearInterval(timer)
})
</script>

<template>
  <section id="lab" :class="{ big: wide }">
    <div id="benchhead">
      <div class="row">
        <h2>{{ activeTask ? '执行现场' : '设备现场' }}</h2>
        <span class="onlinetext">
          <i class="dot" :class="simOnlineCount === 3 ? 'green' : 'orange'" />
          模拟 {{ simOnlineCount }} / 3 在线
        </span>
        <span class="onlinetext" v-if="physicalCount">
          <i class="dot green" /> 真机池 {{ physicalCount }} 台
        </span>
        <span class="onlinetext" v-else-if="mayAndroid || mayHarmony">
          <i class="dot blue" /> 投屏已就绪
        </span>
      </div>
      <div class="row smgap">
        <button class="labbtn" v-if="androidCast.enabled.value" @click="stopCast('android')">停止安卓投屏</button>
        <button class="labbtn" v-if="harmonyCast.enabled.value" @click="stopCast('harmony')">停止鸿蒙投屏</button>
        <button class="labbtn" @click="emit('open-pool')">
          <Server :size="15" /> 真机池
        </button>
        <button class="icon-btn" :title="wide ? '还原视图' : '放大设备'" @click="wide = !wide">
          <component :is="wide ? Minimize2 : Maximize2" :size="17" />
        </button>
      </div>
    </div>

    <div id="canvas" ref="canvas">
      <div id="rack" :style="{ '--scale': scale, height: compact ? '455px' : '714px' }">
        <svg v-if="!compact" viewBox="0 0 640 715" class="cabling" fill="none" aria-hidden="true">
          <g v-for="(path, i) in wirePaths" :key="path">
            <path
              v-for="([w, c, y, alpha], n) in layers"
              :key="n"
              :d="path"
              :stroke="c"
              :stroke-width="w"
              :transform="'translate(' + y * 0.8 + ' ' + y + ')'"
              :opacity="alpha"
            />
            <path
              v-if="i < 3 ? display[i].busy || display[i].phone : display.some(o => o.busy || o.phone)"
              :d="path"
              class="dataPulse"
              stroke-dasharray="7 94"
              stroke="#5565fb"
              stroke-width="3.6"
              stroke-linecap="round"
            />
          </g>
          <path d="M381 646H473" stroke="#899abd" stroke-width="1.7" stroke-dasharray="4 5" />
        </svg>

        <div
          v-for="(row, i) in display"
          :key="row.key"
          class="phoneDock"
          :class="['os' + i, { executing: row.busy || row.phone, off: !row.live && !row.phone }]"
          :style="{ left: pos[i] - 91 + 'px' }"
        >
          <button
            class="oslabel"
            @click="row.canCast && !row.phone ? startCast(row.key) : openPhone(row)"
            :title="row.canCast && !row.phone ? `启动 ${row.label} 真机投屏` : undefined"
          >
            <svg v-if="i === 0" viewBox="0 0 26 20" width="22" height="19">
              <path fill="#22ad69" d="M1 17C1 11 6 6 13 6s12 5 12 11Z" />
              <path d="M8 8 5 3m13 5 3-5" stroke="#22ad69" stroke-width="1.7" stroke-linecap="round" />
              <circle cx="8" cy="13" r="1.2" fill="white" />
              <circle cx="18" cy="13" r="1.2" fill="white" />
            </svg>
            <svg v-else-if="i === 1" viewBox="0 0 24 24" width="20" height="20">
              <circle cx="12" cy="10" r="7.4" fill="none" stroke="#225fd8" stroke-width="3.2" />
              <path d="M6 21H18" stroke="#225fd8" stroke-width="2.8" stroke-linecap="round" />
            </svg>
            <Apple v-else :size="17" fill="currentColor" />
            <span>{{ row.label }}</span>
            <i class="dot" :class="row.phone && row.live ? 'green' : !row.live ? 'neutral' : row.busy ? 'blue' : 'green'" />
            <small v-if="row.canCast && !row.phone" class="preview-entry">
              <Radio :size="13" /> 真机投屏
            </small>
            <small v-else-if="row.phone" class="physical-label">{{ row.shown }}</small>
            <small v-else :style="{ color: row.verdict === 'FAIL' ? '#be4127' : '' }">{{ row.shown }}</small>
          </button>

          <button class="hardware" @click="openPhone(row)" :aria-label="`查看 ${row.label} 画面`">
            <i v-for="r in 4" :key="r" :class="'rim rim' + r"></i>
            <div class="deviceGlass">
              <div class="bezel">
                <div class="phonePix">
                  <template v-if="row.phone && row.cast">
                    <img
                      v-if="row.cast.frame.value"
                      :src="row.cast.frame.value"
                      :alt="`${row.label} 真机实时画面`"
                      class="real-screen physical"
                      :class="{ controlling: row.cast.control.value }"
                      v-on="row.cast.mouse"
                      draggable="false"
                    />
                    <div v-else class="waiting-phone">
                      <RefreshCw class="spin" :size="32" />
                      <span>{{ row.cast.message.value || '正在连接真机…' }}</span>
                    </div>
                  </template>
                  <div v-else-if="row.photo" class="sim-shot-wrap">
                    <img :src="row.photo" alt="模拟执行截图" class="real-screen" />
                    <span class="sim-badge">模拟截图 · {{ verdictLabel(row.verdict || 'DEMO') }}</span>
                  </div>
                  <div v-else-if="row.live" class="wall" :class="'wall-' + i">
                    <div class="signals"><Signal :size="18" /><Wifi :size="17" /><BatteryFull :size="22" /></div>
                    <div class="wall-time">{{ stamp }}</div>
                    <div class="wall-label">{{ row.busy ? '正在执行' : '浏览器模拟' }}</div>
                    <div v-if="row.canCast && !row.busy" class="wall-hint">点击「真机投屏」查看实机</div>
                    <div v-if="row.busy" class="busy-layer">
                      <RefreshCw class="spin" :size="26" /> 等待本轮截图
                    </div>
                    <div class="handle"></div>
                  </div>
                  <div v-else class="gone"><PlugZap :size="50" />{{ row.shown }}</div>
                </div>
                <div class="cutout" v-if="!row.photo && !row.phone"><i /></div>
              </div>
              <div v-if="!row.phone" class="reflection"></div>
            </div>
          </button>
        </div>

        <template v-if="!compact">
          <button
            v-for="(row, i) in display"
            :key="row.key"
            class="plug"
            :class="{ unplug: !row.live && !row.phone }"
            :style="{ left: pos[i] - 15 + 'px' }"
            @click="emit('open-pool')"
            :title="`${row.label} 连接状态`"
          >
            <span />
          </button>
          <button class="hub" @click="emit('open-pool')" title="USB Hub 与设备池">
            <span class="hubdeck">
              <i
                v-for="(row, i) in display"
                :key="row.key"
                class="portGroup"
                :style="{ left: 49 + i * 110 + 'px' }"
              >
                <i />
                <em class="portlight" :class="{ on: row.live || row.phone }"></em>
              </i>
              <span>USB&nbsp; HUB</span>
            </span>
            <span class="hubedge"><i /><i /><i /><i /></span>
          </button>
          <button class="miniBox" :class="{ off: simOnlineCount === 0 }" @click="emit('open-pool')" title="Mac mini 中控节点">
            <span class="macTop"><Apple fill="currentColor" :size="32" /></span>
            <span class="front"><i /><i /><em /><u /></span>
          </button>
          <button class="macInfo" @click="emit('open-pool')">
            <b>Mac mini</b>
            <span><i class="dot" :class="simOnlineCount > 0 ? 'green' : 'neutral'" />{{ simOnlineCount > 0 ? '节点在线' : '未连接' }}</span>
          </button>
          <button class="ciInfo" @click="emit('open-pool')">
            <span class="serverRack"><i /><i /></span>
            <span><b>本机归档</b><small><i class="dot green" />在线</small></span>
          </button>
        </template>
      </div>
    </div>

    <div id="benchfoot">
      <span class="row">
        <Radio :size="15" />
        <template v-if="androidCast.enabled.value">
          Android {{ androidCast.macLabel.value }} · {{ androidCast.control.value ? '鼠标控制已开启（点击/拖动/滚轮）' : '只读预览中 · 点手机画面放大控制' }}
        </template>
        <template v-else-if="harmonyCast.enabled.value">
          HarmonyOS {{ harmonyCast.macLabel.value }} · {{ harmonyCast.control.value ? '鼠标控制已开启' : '只读预览中 · 点手机画面放大控制' }}
        </template>
        <template v-else-if="androidCast.message.value || harmonyCast.message.value">
          <span class="err">{{ androidCast.message.value ? `Android：${androidCast.message.value}` : `HarmonyOS：${harmonyCast.message.value}` }}</span>
        </template>
        <template v-else>
          浏览器模拟与真机投屏严格分离 · 点「真机投屏」查看实机，点画面放大
        </template>
      </span>
      <button v-if="androidCast.enabled.value && androidCast.operable.value" class="labbtn mouse-toggle" :class="{ armed: androidCast.control.value }" @click="androidCast.arm(!androidCast.control.value)">
        {{ androidCast.control.value ? '退出控制' : '开启鼠标控制' }}
      </button>
      <button v-else-if="harmonyCast.enabled.value && harmonyCast.operable.value" class="labbtn mouse-toggle" :class="{ armed: harmonyCast.control.value }" @click="harmonyCast.arm(!harmonyCast.control.value)">
        {{ harmonyCast.control.value ? '退出控制' : '开启鼠标控制' }}
      </button>
    </div>

    <dialog ref="zoom" class="phone-zoom" aria-label="真机投屏放大视图" @click.self="zoom.close()" @close="onZoomClose">
      <div v-if="activeCastObj && activeCastObj.enabled.value" class="phone-view">
        <header>
          <b>{{ zoomTarget === 'android' ? 'Android 真机 (scrcpy)' : 'HarmonyOS 真机' }}</b>
          <button v-if="zoomTarget === 'android'" class="labbtn" @click="activeCastObj.quality">
            {{ activeCastObj.clear.value ? '切换流畅' : '切换清晰' }}
          </button>
          <button v-else-if="activeCastObj.live?.value" class="labbtn" @click="activeCastObj.quality">
            {{ activeCastObj.clear.value ? '切换流畅' : '切换清晰' }}
          </button>
          <button class="labbtn" @click="zoom.close()">收起</button>
          <button class="labbtn" @click="stopCast(zoomTarget)">停止投屏</button>
        </header>
        <img
          v-if="activeCastObj.frame.value"
          :src="activeCastObj.frame.value"
          alt="放大的真机画面"
          :class="{ controlling: activeCastObj.control.value }"
          v-on="activeCastObj.mouse"
          draggable="false"
        />
        <div v-else class="no-preview">
          <RefreshCw class="spin" :size="30" />
          <span>{{ activeCastObj.message.value || '正在建立连接…' }}</span>
        </div>
        <footer>
          <span>{{ [activeCastObj.macLabel.value, activeCastObj.stats.value].filter(Boolean).join(' · ') || '连接中' }}</span>
          <button
            v-if="activeCastObj.operable.value"
            class="labbtn mouse-toggle"
            :class="{ armed: activeCastObj.control.value }"
            @click="activeCastObj.arm(!activeCastObj.control.value)"
          >
            {{ activeCastObj.control.value ? '退出控制' : '开启鼠标控制' }}
          </button>
        </footer>
      </div>
    </dialog>
  </section>
</template>

<style scoped>
#lab {
  display: flex;
  flex-direction: column;
  position: relative;
  min-height: 0;
  height: 100%;
}
.wall {
  width: 100%;
  height: 100%;
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 28px 20px 26px;
  color: #fff;
}
.wall-0 {
  background: radial-gradient(circle at 20% 20%, #34d399 0%, transparent 48%),
    radial-gradient(circle at 80% 80%, #2563eb 0%, transparent 55%),
    linear-gradient(155deg, #0f172a 0%, #1e293b 52%, #0f3a4a 100%);
}
.wall-1 {
  background: radial-gradient(circle at 75% 18%, #60a5fa 0%, transparent 48%),
    radial-gradient(circle at 20% 78%, #6366f1 0%, transparent 55%),
    linear-gradient(155deg, #172554 0%, #1e3a8a 52%, #312e81 100%);
}
.wall-2 {
  background: radial-gradient(circle at 30% 22%, #a5b4fc 0%, transparent 48%),
    radial-gradient(circle at 78% 72%, #f472b6 0%, transparent 55%),
    linear-gradient(155deg, #1e1b4b 0%, #312e81 48%, #4c1d95 100%);
}
.signals {
  width: 100%;
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  opacity: 0.9;
  margin-top: 10px;
}
.wall-time {
  font-size: 74px;
  font-weight: 600;
  letter-spacing: -2px;
  margin-top: 80px;
  text-shadow: 0 6px 24px rgba(0, 0, 0, 0.28);
}
.wall-label {
  margin-top: 14px;
  font-size: 20px;
  padding: 7px 18px;
  border-radius: 99px;
  background: rgba(255, 255, 255, 0.16);
  backdrop-filter: blur(8px);
}
.wall-hint {
  margin-top: auto;
  margin-bottom: 42px;
  font-size: 19px;
  opacity: 0.85;
  text-align: center;
}
.handle {
  position: absolute;
  bottom: 16px;
  width: 120px;
  height: 7px;
  border-radius: 99px;
  background: rgba(255, 255, 255, 0.72);
}
.busy-layer {
  margin-top: auto;
  margin-bottom: 42px;
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 20px;
  background: rgba(15, 23, 42, 0.55);
  padding: 10px 18px;
  border-radius: 12px;
}
.real-screen {
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
  background: #0b1020;
}
.sim-shot-wrap { position: relative; width: 100%; height: 100%; }
.sim-badge {
  position: absolute;
  left: 50%;
  bottom: 24px;
  transform: translateX(-50%);
  padding: 5px 14px;
  border-radius: 99px;
  background: rgba(15, 23, 42, 0.78);
  color: #fff;
  font-size: 18px;
  font-weight: 600;
  white-space: nowrap;
  pointer-events: none;
}
.gone {
  height: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 16px;
  font-size: 24px;
  color: #94a3b8;
  background: #0f172a;
}
#lab .preview-entry {
  display: inline-flex;
  justify-self: center;
  align-items: center;
  gap: 4px;
  padding: 0 9px;
  line-height: 1.45;
  border-radius: 14px;
  color: #4145cd;
  background: #f9faff;
  border: 1px solid #c5ccff;
  font-weight: 600;
}
#lab .oslabel:hover .preview-entry { background: #e5e9ff; }
#lab .physical-label { color: #454ace; font-weight: 600; font-size: 11px; font-variant-numeric: tabular-nums; }
.controlling { cursor: crosshair; touch-action: none; user-select: none; -webkit-user-drag: none; }
.mouse-toggle { color: #fff; background: #4658f5; border: none; font-weight: 600; }
.mouse-toggle:hover { background: #3647d9; }
.mouse-toggle.armed { background: #b91c1c; }
.waiting-phone {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-direction: column;
  height: 100%;
  gap: 20px;
  padding: 28px;
  font-size: 22px;
  text-align: center;
  background: #161c33;
  color: #fff;
}
.phone-zoom {
  margin: auto;
  width: min(440px, 94vw);
  border: 0;
  border-radius: 18px;
  padding: 0;
  background: #101524;
  color: #fff;
}
.phone-zoom::backdrop { background: rgba(12, 18, 36, 0.8); }
.phone-view { display: flex; flex-direction: column; width: 100%; }
.phone-view header, .phone-view footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px;
  gap: 8px;
  flex-wrap: wrap;
}
.phone-view header b { flex: 1; font-size: 14px; }
.phone-view img {
  height: min(74dvh, calc(100dvh - 164px));
  width: 100%;
  object-fit: contain;
  background: #050608;
}
.phone-view .labbtn {
  background: rgba(255, 255, 255, 0.12);
  color: #fff;
  border-color: rgba(255, 255, 255, 0.22);
}
.phone-view .mouse-toggle { background: #4658f5; }
.phone-view .mouse-toggle.armed { background: #b91c1c; }
.no-preview {
  display: grid;
  place-content: center;
  justify-items: center;
  gap: 14px;
  height: 45dvh;
  color: #dae2fa;
}
.spin { animation: spin 1.1s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
</style>
