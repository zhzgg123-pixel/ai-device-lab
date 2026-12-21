<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import {
  ArrowLeft,
  Box,
  ExternalLink,
  History,
  MonitorSmartphone,
  PanelsTopLeft,
  RefreshCw,
  ShieldCheck,
  Sparkles,
} from '@lucide/vue'
import DeviceStage from './DeviceStage.vue'
import {
  aiModeLabel,
  deviceLabel,
  DRIVER_DESC_LABELS,
  DRIVER_STATE_LABELS,
  fileLabel,
  phaseLabel,
  roleLabel,
  scenarioDesc,
  scenarioLabel,
  scopeLabel,
  summaryLabel,
  verdictLabel,
} from './labels.js'

const view = ref('desk') // 'desk' | 'history' | 'fleet'
const home = ref(null)
const selectedTarget = ref('target-demo-v1-bug')
const selectedDevices = ref(['android'])
const aiMode = ref('agy')
const agyInfo = ref({ ready: false, models: [], client: '', reason: '' })
const selectedModel = ref('')
const maxRounds = ref(2)
const requestText = ref(
  '重点验证 0 元免费商品切换到双人分账并离开重进后的双方应付金额，同时核对个人优惠券是否误摊到对方账单；如果首轮发现异常或未测边界，请在第二轮自主补充零元券和重进边界用例，最后汇总未测缺口。'
)
const taskTitle = ref('免费商品分账与个人券隔离验收')
const activeTask = ref(null)
const shotModal = ref(null)
const error = ref('')
const busy = ref(false)
let pollTimer = null

const tabs = [
  ['desk', '工作台', PanelsTopLeft],
  ['history', '验收记录', History],
  ['fleet', '真机池', MonitorSmartphone],
]

const isLocalAdmin = computed(() => home.value?.user?.id === 'local')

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
  view.value = 'desk'
}

function toggleDevice(id) {
  selectedDevices.value = selectedDevices.value.includes(id)
    ? selectedDevices.value.filter(x => x !== id)
    : [...selectedDevices.value, id]
}

function verdictClass(v) {
  if (v === 'PASS') return 'ok'
  if (v === 'FAIL') return 'bad'
  if (v === 'BLOCKED' || v === 'INCONCLUSIVE') return 'warn'
  return 'off'
}

onMounted(async () => {
  await signInTicket().catch(e => { error.value = e.message })
  await loadHome()
  await loadAgyModels(false)
  pollTimer = setInterval(async () => {
    if (!home.value) return
    await loadHome()
    if (activeTask.value?.task?.status === 'running') {
      activeTask.value = await api(`/api/tasks/${activeTask.value.task.id}`).catch(() => activeTask.value)
    }
  }, 2200)
})
onBeforeUnmount(() => clearInterval(pollTimer))
</script>

<template>
  <div class="app-shell">
    <header class="topbar">
      <button class="wordmark" @click="view = 'desk'; activeTask = null">
        <span class="brand"><Box :size="22" stroke-width="2.1" /></span>
        <strong>AI Device <span>Lab</span></strong>
      </button>
      <nav>
        <button
          v-for="[id, label, icon] in tabs"
          :key="id"
          :class="{ selected: view === id }"
          @click="view = id"
        >
          <component :is="icon" :size="16" /> {{ label }}
        </button>
      </nav>
      <div class="rightbar" v-if="home">
        <span class="status-chip" :class="agyInfo.ready ? 'ok' : 'off'">
          <Sparkles :size="13" /> {{ agyInfo.ready ? `agy ${agyInfo.client}` : 'agy 未就绪' }}
        </span>
        <span class="project-label"><i class="dot blue" />{{ home.project?.name }}</span>
        <span class="avatar">{{ home.user?.id === 'local' ? '我' : (home.user?.name || 'U')[0] }}</span>
      </div>
    </header>

    <div v-if="error" class="alert">{{ error }}</div>

    <!-- Main Workbench (Codex Hardware Stage + Right Compose/Report Panel) -->
    <main v-if="home && view === 'desk'" class="workspace">
      <DeviceStage
        :simulated-devices="home.simulatedDevices"
        :physical-devices="home.physicalDevices"
        :active-task="activeTask"
        :android-configured="home.androidPreviewConfigured"
        :harmony-configured="home.previewConfigured"
        :is-local-admin="isLocalAdmin"
        @open-pool="view = 'fleet'"
        @open-shot="shotModal = $event"
      />

      <aside class="sidepanel">
        <!-- Compose New Verification Task -->
        <div v-if="!activeTask" class="pane">
          <div class="pane-head">
            <h2>发起验收任务</h2>
            <span class="muted">支持自然语言 + 盲审补测</span>
          </div>

          <div class="field">
            <span>执行引擎</span>
            <div class="seg">
              <button type="button" :class="{ active: aiMode === 'agy' }" @click="aiMode = 'agy'">
                <Sparkles :size="14" /> agy CLI (Gemini)
              </button>
              <button type="button" :class="{ active: aiMode === 'direct' }" @click="aiMode = 'direct'">
                直接执行（无 AI）
              </button>
            </div>
          </div>

          <div class="field" v-if="aiMode === 'agy'">
            <div class="row between">
              <span>Gemini 模型</span>
              <button type="button" class="link-btn" @click="loadAgyModels(true)">
                <RefreshCw :size="12" /> 刷新
              </button>
            </div>
            <div class="row gap8">
              <select v-model="selectedModel" :disabled="!agyInfo.ready" style="flex: 1">
                <option v-for="m in agyInfo.models" :key="m" :value="m">{{ m }}</option>
              </select>
              <select v-model.number="maxRounds" style="width: 112px">
                <option :value="1">1 轮</option>
                <option :value="2">2 轮补测</option>
              </select>
            </div>
            <span v-if="!agyInfo.ready" class="err mini">{{ agyInfo.reason || '请在终端运行 agy 登录' }}</span>
          </div>

          <label class="field">
            <span>测试对象</span>
            <select v-model="selectedTarget">
              <option v-for="t in home.targets" :key="t.id" :value="t.id">{{ t.name }}</option>
            </select>
          </label>

          <label class="field">
            <span>任务标题</span>
            <input v-model="taskTitle" />
          </label>

          <label class="field" v-if="aiMode === 'agy'">
            <span>自然语言测试要求</span>
            <textarea v-model="requestText" rows="4" placeholder="用大白话描述想测的功能、重点和边界…"></textarea>
          </label>

          <div class="field">
            <span>模拟浏览器档位（真机池见顶部「真机池」）</span>
            <div class="seg">
              <button
                v-for="id in ['android', 'harmony', 'ios']"
                :key="id"
                type="button"
                :class="{ active: selectedDevices.includes(id) }"
                @click="toggleDevice(id)"
              >{{ deviceLabel(id) }}</button>
            </div>
          </div>

          <button
            class="primary-cta"
            :disabled="busy || !selectedDevices.length || (aiMode === 'agy' && !agyInfo.ready)"
            @click="submitTask"
          >
            {{ busy ? '正在提交…' : aiMode === 'agy' ? '开始 AI 验收（agy CLI）' : '开始直接执行' }}
          </button>

          <div class="sub-section" v-if="home.tasks?.length">
            <h3>最近任务</h3>
            <button class="hist-row" v-for="t in home.tasks.slice(0, 6)" :key="t.id" @click="openTask(t.id)">
              <span class="truncate">{{ t.title }}</span>
              <span class="tag" :class="verdictClass(t.verdict)">{{ verdictLabel(t.verdict || t.status) }}</span>
            </button>
          </div>
        </div>

        <!-- Active Task Detail & Report -->
        <div v-else class="pane">
          <div class="row between">
            <button class="link-btn" @click="activeTask = null">
              <ArrowLeft :size="14" /> 返回新建
            </button>
            <a class="link-btn" :href="`/api/tasks/${activeTask.task.id}/report.html`" target="_blank">
              导出 HTML <ExternalLink :size="13" />
            </a>
          </div>

          <div class="task-header">
            <h2>{{ activeTask.task.title }}</h2>
            <span class="tag" :class="verdictClass(activeTask.verdict)">{{ verdictLabel(activeTask.verdict) }}</span>
          </div>

          <p class="mini muted">
            引擎：<b>{{ aiModeLabel(activeTask.aiMode) }}</b>
            <span v-if="activeTask.model"> · <code>{{ activeTask.model }}</code></span>
            · 阶段：<b>{{ phaseLabel(activeTask.task.phase) }}</b>
          </p>
          <p class="scope-box">{{ scopeLabel(activeTask.scopeNote) }}</p>
          <p v-if="activeTask.task.reason" class="err mini">{{ activeTask.task.reason }}</p>

          <div class="kpi-row">
            <div class="kpi"><b>{{ activeTask.counts.total }}</b><span>总用例</span></div>
            <div class="kpi ok"><b>{{ activeTask.counts.pass }}</b><span>通过</span></div>
            <div class="kpi bad"><b>{{ activeTask.counts.fail }}</b><span>失败</span></div>
            <div class="kpi warn"><b>{{ activeTask.counts.blocked + activeTask.counts.inconclusive }}</b><span>阻断/待定</span></div>
          </div>

          <h3>执行明细</h3>
          <div class="job-list">
            <div class="job-card" v-for="j in activeTask.jobs" :key="j.id" :title="scenarioDesc(j.scenario)">
              <div class="row between">
                <b>第 {{ j.round }} 轮 · {{ scenarioLabel(j.scenario) }}</b>
                <span class="tag" :class="verdictClass(j.verdict)">{{ verdictLabel(j.verdict || j.status) }}</span>
              </div>
              <div class="mini muted">{{ deviceLabel(j.device) }} · {{ summaryLabel(j.summary) }}</div>
              <div class="case-id-note">{{ j.scenario }}</div>
              <div v-if="(j.evidence || []).some(f => f.mime?.startsWith('image/') && f.delivery)" class="shot-row">
                <button
                  v-for="f in j.evidence.filter(e => e.mime?.startsWith('image/') && e.delivery)"
                  :key="f.name"
                  class="shot-chip"
                  @click="shotModal = { url: `/api/evidence/${f.delivery}/${f.name}`, title: `${deviceLabel(j.device)} · 第 ${j.round} 轮 ${scenarioLabel(j.scenario)} · ${fileLabel(f.name)}` }"
                >
                  <img :src="`/api/evidence/${f.delivery}/${f.name}`" :alt="fileLabel(f.name)" />
                  <span>{{ fileLabel(f.name) }}</span>
                </button>
              </div>
            </div>
          </div>

          <div v-if="activeTask.reviews?.length" class="sub-section">
            <h3>独立盲审意见</h3>
            <div class="review-card" v-for="rv in activeTask.reviews" :key="rv.round">
              <div class="row between">
                <b>第 {{ rv.round }} 轮盲审</b>
                <span class="tag" :class="verdictClass(rv.observations?.verdictOpinion)">
                  {{ verdictLabel(rv.observations?.verdictOpinion) }}
                </span>
              </div>
              <p class="mini">{{ rv.observations?.summary }}</p>
            </div>
          </div>

          <div v-if="activeTask.calls?.length" class="sub-section">
            <h3>模型调用回执</h3>
            <table class="mini-tbl">
              <thead>
                <tr><th>轮次</th><th>角色</th><th>实际模型</th><th>耗时</th></tr>
              </thead>
              <tbody>
                <tr v-for="cl in activeTask.calls" :key="cl.id">
                  <td>第 {{ cl.round }} 轮</td>
                  <td>{{ roleLabel(cl.role) }}</td>
                  <td><code>{{ cl.receipt?.actual || '-' }}</code></td>
                  <td>{{ cl.receipt?.elapsed_ms ?? '-' }} ms</td>
                </tr>
              </tbody>
            </table>
          </div>

          <div v-if="activeTask.gaps?.length" class="sub-section">
            <h3>未测缺口</h3>
            <ul class="gap-list">
              <li v-for="(g, i) in activeTask.gaps" :key="i">{{ g }}</li>
            </ul>
          </div>
        </div>
      </aside>
    </main>

    <!-- History View -->
    <main v-else-if="home && view === 'history'" class="page-wrap">
      <div class="card-block">
        <h2>验收记录</h2>
        <table class="full-tbl">
          <thead>
            <tr><th>任务</th><th>测试对象</th><th>状态</th><th>结论</th><th>操作</th></tr>
          </thead>
          <tbody>
            <tr v-for="t in home.tasks" :key="t.id">
              <td>{{ t.title }}</td>
              <td>{{ t.targetName }}</td>
              <td>{{ verdictLabel(t.status) }}</td>
              <td><span class="tag" :class="verdictClass(t.verdict)">{{ verdictLabel(t.verdict || t.status) }}</span></td>
              <td><button class="link-btn" @click="openTask(t.id)">查看详情</button></td>
            </tr>
          </tbody>
        </table>
        <p v-if="!home.tasks?.length" class="muted mini" style="margin-top: 10px">暂无记录，去工作台发起第一轮验收吧。</p>
      </div>
    </main>

    <!-- Fleet / Device Pool View -->
    <main v-else-if="home && view === 'fleet'" class="page-wrap">
      <div class="fleet-grid">
        <div class="card-block">
          <h2>真机池</h2>
          <p class="mini muted" style="margin-bottom: 12px">
            在接有 USB Hub 的 Mac mini 上启动 <code>python -m lab.host_agent.server</code>，并在节点端配置 <code>LAB_HOST_AGENT_URL</code>。AI 自动执行任务期间，真机画面会自动锁定为只读，防止人工误触抢控。
          </p>
          <div class="pool-list">
            <div class="pool-item" v-for="d in home.physicalDevices" :key="d.id">
              <div>
                <strong>{{ d.label }}</strong>
                <div class="mini muted">{{ d.family }} · {{ d.stats?.transport || '未知' }} · <code>{{ d.id }}</code></div>
              </div>
              <div>
                <span class="tag" :class="d.viewerMode === 'read-only' ? 'warn' : d.viewerMode === 'manual' ? 'info' : 'off'">
                  {{ d.viewerMode === 'read-only' ? '只读锁定' : d.viewerMode === 'manual' ? '人工接管' : '空闲' }}
                </span>
                <span class="tag" :class="d.online ? 'ok' : 'off'">{{ d.online ? '在线' : '离线' }}</span>
              </div>
            </div>
            <div class="pool-item" v-if="!home.physicalDevices?.length">
              <div>
                <strong>暂未上报真机到动态池</strong>
                <div class="mini muted">本机实时投屏配置：Android {{ home.androidPreviewConfigured ? '已配置' : '未配置' }} · HarmonyOS {{ home.previewConfigured ? '已配置' : '未配置' }}</div>
              </div>
              <span class="tag off">{{ home.hostAgentConfigured ? '等待真机上报' : '未接入真机 Agent' }}</span>
            </div>
          </div>
        </div>

        <div class="card-block">
          <h2>模拟浏览器视口</h2>
          <div class="pool-list">
            <div class="pool-item" v-for="d in home.simulatedDevices" :key="d.id">
              <div>
                <strong>{{ d.label }}</strong>
                <div class="mini muted">Chromium 视口 · {{ d.stats?.viewport?.join('×') || '-' }}</div>
              </div>
              <span class="tag" :class="d.online ? 'ok' : 'off'">{{ d.online ? '在线' : '离线' }}</span>
            </div>
          </div>
        </div>

        <div class="card-block wide">
          <h2>真机自动执行驱动边界</h2>
          <div class="driver-grid">
            <div class="pool-item" v-for="(info, key) in home.physical" :key="key">
              <div>
                <strong><ShieldCheck :size="14" /> {{ info.tool }}</strong>
                <div class="mini muted">{{ DRIVER_DESC_LABELS[key] || info.missing }}</div>
              </div>
              <span class="tag off">{{ DRIVER_STATE_LABELS[info.state] || info.state }}</span>
            </div>
          </div>
        </div>
      </div>
    </main>

    <div v-if="shotModal" class="modal-mask" @click.self="shotModal = null">
      <div class="shot-box">
        <div class="row between"><b>{{ shotModal.title }}</b><button class="link-btn" @click="shotModal = null">关闭</button></div>
        <img :src="shotModal.url" :alt="shotModal.title" />
      </div>
    </div>
  </div>
</template>
