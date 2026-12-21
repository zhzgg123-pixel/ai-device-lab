<script setup>
import { computed, onMounted, ref } from 'vue'
import { useAndroidPreview } from './useAndroidPreview.js'
import { useHarmonyPreview } from './useHarmonyPreview.js'

const home = ref(null)
const selectedTarget = ref('target-demo-v1-bug')
const selectedDevices = ref(['android'])
const aiMode = ref('agy')
const agyInfo = ref({ ready: false, models: [], client: '', reason: '' })
const selectedModel = ref('')
const maxRounds = ref(2)
const requestText = ref('Verify free-item split-pay pricing and personal coupon isolation. Check for missing edge cases after Round 1.')
const taskTitle = ref('AI Checkout Verification')
const activeTask = ref(null)
const error = ref('')
const busy = ref(false)
const canPreview = computed(() => Boolean(home.value?.previewConfigured && home.value?.user?.id === 'local'))
const canAndroidPreview = computed(() => Boolean(home.value?.androidPreviewConfigured && home.value?.user?.id === 'local'))
const preview = useHarmonyPreview(canPreview)
const androidPreview = useAndroidPreview(canAndroidPreview)

async function api(path, opts = {}) {
  const res = await fetch(path, {
    ...opts,
    headers: { 'Content-Type': 'application/json', 'X-Lab': '1', ...(opts.headers || {}) },
  })
  if (!res.ok) {
    const body = await res.json().catch(() => ({}))
    throw new Error(body.detail || `HTTP ${res.status}`)
  }
  return res.json()
}

async function signInTicket() {
  const m = location.hash.match(/ticket=([^&]+)/)
  if (!m) return
  await api('/api/login', { method: 'POST', body: JSON.stringify({ ticket: decodeURIComponent(m[1]) }) })
  history.replaceState(null, '', location.pathname)
}

async function loadHome() {
  try {
    home.value = await api('/api/home')
    error.value = ''
  } catch (e) {
    error.value = e.message
  }
}

async function loadAgyModels(refresh = false) {
  try {
    const res = await api(`/api/models?provider=agy${refresh ? '&refresh=true' : ''}`)
    agyInfo.value = res.Gemini || { ready: false, models: [], reason: 'agy CLI unavailable' }
    if (agyInfo.value.ready && !agyInfo.value.models.includes(selectedModel.value)) {
      selectedModel.value = agyInfo.value.models.includes('gemini-4-neon-low')
        ? 'gemini-4-neon-low'
        : agyInfo.value.models[0]
    }
  } catch (e) {
    agyInfo.value = { ready: false, models: [], reason: e.message }
  }
}

async function submitTask() {
  busy.value = true
  error.value = ''
  try {
    const { id } = await api('/api/tasks', {
      method: 'POST',
      body: JSON.stringify({
        target: selectedTarget.value,
        devices: selectedDevices.value,
        title: taskTitle.value,
        request: requestText.value,
        aiMode: aiMode.value,
        model: aiMode.value === 'agy' ? selectedModel.value : '',
        maxRounds: maxRounds.value,
      }),
    })
    await loadHome()
    await openTask(id)
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

async function openTask(id) {
  activeTask.value = await api(`/api/tasks/${id}`)
  if (activeTask.value.task.status === 'running') {
    setTimeout(() => openTask(id), 1500)
  }
}

function toggleDevice(id) {
  selectedDevices.value = selectedDevices.value.includes(id)
    ? selectedDevices.value.filter(x => x !== id)
    : [...selectedDevices.value, id]
}

onMounted(async () => {
  await signInTicket().catch(e => { error.value = e.message })
  await loadHome()
  await loadAgyModels(false)
})
</script>

<template>
  <div class="shell">
    <header class="topbar">
      <div>
        <h1>AI Device Lab</h1>
        <p class="muted">Multi-device QA workbench · Dual-model review · Live HarmonyOS preview</p>
      </div>
      <div class="pill" v-if="home">{{ home.user?.name }}</div>
    </header>

    <div v-if="error" class="alert">{{ error }}</div>

    <main v-if="home" class="grid">
      <section class="panel">
        <h2>Simulated Viewports</h2>
        <div class="devices">
          <div class="device-card" v-for="d in home.simulatedDevices" :key="d.id">
            <div class="row">
              <strong>{{ d.label }}</strong>
              <span class="tag" :class="d.online ? 'ok' : 'off'">{{ d.online ? 'online' : 'offline' }}</span>
            </div>
            <div class="mini muted">Simulated Chromium viewport · {{ d.stats?.viewport?.join('×') || '-' }} · viewer: {{ d.viewerMode }}</div>
          </div>
        </div>

        <h2 class="section-gap">Physical Device Pool</h2>
        <div class="devices">
          <div class="device-card physical" v-for="d in home.physicalDevices" :key="d.id">
            <div class="row">
              <strong>{{ d.label }}</strong>
              <span>
                <span class="tag" :class="d.viewerMode === 'read-only' ? 'warn' : d.viewerMode === 'manual' ? 'info' : 'off'">
                  {{ d.viewerMode === 'read-only' ? 'READ-ONLY' : d.viewerMode === 'manual' ? 'MANUAL' : 'IDLE' }}
                </span>
                <span class="tag" :class="d.online ? 'ok' : 'off'">{{ d.state }}</span>
              </span>
            </div>
            <div class="mini muted">
              {{ d.family }} · {{ d.stats?.transport || 'unknown' }} · <code>{{ d.id }}</code>
            </div>
          </div>
          <div class="device-card physical" v-if="!home.physicalDevices?.length">
            <div class="row">
              <strong>No physical devices reported</strong>
              <span class="tag off">{{ home.hostAgentConfigured ? 'waiting' : 'agent not configured' }}</span>
            </div>
            <div class="mini muted">
              Start <code>python -m lab.host_agent.server</code> next to the USB Hub and set <code>LAB_HOST_AGENT_URL</code> on the node.
            </div>
          </div>
          <div class="device-card physical" v-for="(info, key) in home.physical" :key="key">
            <div class="row">
              <strong>{{ info.tool }}</strong>
              <span class="tag off">{{ info.state }}</span>
            </div>
            <div class="mini muted">Driver boundary (fail-closed until commissioned on real hardware)</div>
          </div>
        </div>

        <div class="preview-box">
          <div class="row">
            <strong>HarmonyOS Live Preview</strong>
            <span class="tag" :class="home.previewConfigured ? 'ok' : 'off'">
              {{ home.previewConfigured ? 'configured' : 'not configured' }}
            </span>
          </div>
          <p class="mini muted">
            Configured via <code>var/platform/harmony-preview.json</code>. View-only by default; automated runs are isolated from manual touch control.
          </p>
          <div class="btn-row">
            <button @click="preview.start" :disabled="!canPreview || preview.enabled.value">Start Live Cast</button>
            <button @click="preview.stop" :disabled="!preview.enabled.value">Stop</button>
            <button
              v-if="preview.operable.value"
              @click="preview.arm(!preview.control.value)"
            >{{ preview.control.value ? 'Disable Mouse Control' : 'Enable Mouse Control' }}</button>
          </div>
          <div v-if="preview.enabled.value" class="mini muted">
            {{ preview.macLabel.value }} {{ preview.stats.value }}
          </div>
          <div v-if="preview.message.value" class="mini err">{{ preview.message.value }}</div>
          <img
            v-if="preview.frame.value"
            :src="preview.frame.value"
            class="cast-frame"
            alt="HarmonyOS live frame"
            v-on="preview.mouse"
          />
        </div>

        <div class="preview-box">
          <div class="row">
            <strong>Android Live Preview (scrcpy)</strong>
            <span class="tag" :class="home.androidPreviewConfigured ? 'ok' : 'off'">
              {{ home.androidPreviewConfigured ? 'configured' : 'not configured' }}
            </span>
          </div>
          <p class="mini muted">
            Configured via <code>var/platform/android-preview.json</code>. Streams H.264 via <code>scrcpy-server</code> + <code>ffmpeg</code>; click/drag/scroll use native <code>input motionevent</code>.
          </p>
          <div class="btn-row">
            <button @click="androidPreview.start" :disabled="!canAndroidPreview || androidPreview.enabled.value">Start Live Cast</button>
            <button @click="androidPreview.stop" :disabled="!androidPreview.enabled.value">Stop</button>
            <button v-if="androidPreview.enabled.value" @click="androidPreview.quality">
              {{ androidPreview.clear.value ? 'Switch to Smooth' : 'Switch to Clear' }}
            </button>
            <button
              v-if="androidPreview.operable.value"
              @click="androidPreview.arm(!androidPreview.control.value)"
            >{{ androidPreview.control.value ? 'Disable Mouse Control' : 'Enable Mouse Control' }}</button>
          </div>
          <div v-if="androidPreview.enabled.value" class="mini muted">
            {{ androidPreview.macLabel.value }} {{ androidPreview.stats.value }}
          </div>
          <div v-if="androidPreview.message.value" class="mini err">{{ androidPreview.message.value }}</div>
          <img
            v-if="androidPreview.frame.value"
            :src="androidPreview.frame.value"
            class="cast-frame"
            :class="{ armed: androidPreview.control.value }"
            alt="Android live frame"
            v-on="androidPreview.mouse"
          />
        </div>
      </section>

      <section class="panel">
        <h2>Run Verification</h2>
        <div class="field">
          <span>Engine</span>
          <div class="chips">
            <button type="button" :class="{ active: aiMode === 'agy' }" @click="aiMode = 'agy'">agy CLI (Gemini)</button>
            <button type="button" :class="{ active: aiMode === 'direct' }" @click="aiMode = 'direct'">Direct (No AI)</button>
          </div>
        </div>
        <div class="field" v-if="aiMode === 'agy'">
          <div class="row">
            <span>Gemini model ({{ agyInfo.ready ? `agy ${agyInfo.client}` : 'not ready' }})</span>
            <button type="button" class="mini-btn" @click="loadAgyModels(true)">Refresh</button>
          </div>
          <select v-model="selectedModel" :disabled="!agyInfo.ready">
            <option v-for="m in agyInfo.models" :key="m" :value="m">{{ m }}</option>
          </select>
          <span v-if="!agyInfo.ready" class="mini err">{{ agyInfo.reason || 'Run agy in your terminal to sign in.' }}</span>
        </div>
        <div class="field" v-if="aiMode === 'agy'">
          <span>Max rounds (1 = plan only, 2 = plan + blind review + follow-up)</span>
          <select v-model.number="maxRounds">
            <option :value="1">1 round</option>
            <option :value="2">2 rounds</option>
          </select>
        </div>
        <label class="field">
          <span>Target build</span>
          <select v-model="selectedTarget">
            <option v-for="t in home.targets" :key="t.id" :value="t.id">{{ t.name }}</option>
          </select>
        </label>
        <label class="field">
          <span>Task title</span>
          <input v-model="taskTitle" />
        </label>
        <label class="field" v-if="aiMode === 'agy'">
          <span>Natural-language test request</span>
          <textarea v-model="requestText" rows="3"></textarea>
        </label>
        <div class="field">
          <span>Viewport slots (simulated)</span>
          <div class="chips">
            <button
              v-for="id in ['android', 'harmony', 'ios']"
              :key="id"
              type="button"
              :class="{ active: selectedDevices.includes(id) }"
              @click="toggleDevice(id)"
            >{{ id }}</button>
          </div>
        </div>
        <button class="primary" :disabled="busy || !selectedDevices.length || (aiMode === 'agy' && !agyInfo.ready)" @click="submitTask">
          {{ busy ? 'Submitting…' : aiMode === 'agy' ? 'Start AI Run (agy CLI)' : 'Start Direct Run' }}
        </button>

        <h3>Recent Tasks</h3>
        <div class="task-list">
          <button class="task-item" v-for="t in home.tasks" :key="t.id" @click="openTask(t.id)">
            <span>{{ t.title }}</span>
            <span class="tag" :class="t.verdict === 'PASS' ? 'ok' : t.verdict === 'FAIL' ? 'bad' : 'off'">
              {{ t.verdict || t.status }}
            </span>
          </button>
          <p v-if="!home.tasks.length" class="mini muted">No runs yet. Try running both Clean and Seeded Bug targets.</p>
        </div>
      </section>

      <section class="panel wide" v-if="activeTask">
        <div class="row">
          <h2>{{ activeTask.task.title }}</h2>
          <div>
            <span class="tag" :class="activeTask.verdict === 'PASS' ? 'ok' : activeTask.verdict === 'FAIL' ? 'bad' : 'off'">
              {{ activeTask.verdict }}
            </span>
            <a class="export-link" :href="`/api/tasks/${activeTask.task.id}/report.html`" target="_blank">Export HTML</a>
          </div>
        </div>
        <p class="mini muted">
          {{ activeTask.scopeNote }} · Engine: <strong>{{ activeTask.aiMode }}</strong>
          <span v-if="activeTask.model"> · Model: <code>{{ activeTask.model }}</code></span>
          · Phase: <strong>{{ activeTask.task.phase }}</strong>
        </p>
        <p v-if="activeTask.task.reason" class="mini err">{{ activeTask.task.reason }}</p>
        <table class="tbl">
          <thead>
            <tr><th>Round</th><th>Scenario</th><th>Slot</th><th>Verdict</th><th>Summary</th></tr>
          </thead>
          <tbody>
            <tr v-for="j in activeTask.jobs" :key="j.id">
              <td>R{{ j.round }}</td>
              <td>{{ j.scenario }}</td>
              <td>{{ j.device }}</td>
              <td><span class="tag" :class="j.verdict === 'PASS' ? 'ok' : j.verdict === 'FAIL' ? 'bad' : 'off'">{{ j.verdict }}</span></td>
              <td>{{ j.summary }}</td>
            </tr>
          </tbody>
        </table>
        <div v-if="activeTask.reviews?.length" class="sub-block">
          <h3>Independent Blind Reviews</h3>
          <div class="review-card" v-for="rv in activeTask.reviews" :key="rv.round">
            <strong>R{{ rv.round }} · {{ rv.observations?.verdictOpinion }}</strong>
            <p class="mini">{{ rv.observations?.summary }}</p>
          </div>
        </div>
        <div v-if="activeTask.calls?.length" class="sub-block">
          <h3>Model Calls &amp; Receipts</h3>
          <table class="tbl">
            <thead>
              <tr><th>Round</th><th>Role</th><th>Requested</th><th>Actual</th><th>State</th><th>Elapsed</th></tr>
            </thead>
            <tbody>
              <tr v-for="cl in activeTask.calls" :key="cl.id">
                <td>R{{ cl.round }}</td>
                <td>{{ cl.role }}</td>
                <td><code>{{ cl.model }}</code></td>
                <td><code>{{ cl.receipt?.actual || '-' }}</code></td>
                <td>{{ cl.state }}</td>
                <td>{{ cl.receipt?.elapsed_ms ?? '-' }} ms</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-if="activeTask.gaps?.length" class="sub-block">
          <h3>Remaining Gaps</h3>
          <ul class="mini">
            <li v-for="(g, i) in activeTask.gaps" :key="i">{{ g }}</li>
          </ul>
        </div>
      </section>
    </main>
  </div>
</template>
