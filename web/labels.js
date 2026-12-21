// Human-readable Chinese labels for UI display while keeping internal IDs intact for API/DB/tests.

export const SCENARIO_LABELS = {
  'cart.quote': { title: '常规单人报价核对', desc: '20.00 元商品单人下单，核对页面应付金额与接口报价一致' },
  'cart.split_pay': { title: '常规双人分账报价', desc: '26.00 元商品切到双人分账，核对双方应付报价一致' },
  'cart.coupon_personal': { title: '个人优惠券隔离校验', desc: '26.00 元分账使用 8.50 元个人券，对方仍应付 26.00 元' },
  'cart.coupon_zero': { title: '全额个人券抵扣至 0 元', desc: '15.00 元商品使用 15.00 元个人券，本人应付 0.00 元、对方不变' },
  'cart.coupon_penny': { title: '抵扣剩 1 分钱精度边界', desc: '15.00 元商品使用 14.99 元个人券，核对本人应付精确为 0.01 元' },
  'cart.free_item': { title: '0 元免费商品分账与重进', desc: '0.00 元商品切双人分账并离开重进，双方应付必须保持 0.00 元' },
  'cart.reentry': { title: '离开重进报价一致性', desc: '从单人切双人分账、离开再重进，核对报价与服务端状态一致' },
}

const FIELD_LABELS = {
  ownerFen: '本人应付金额',
  partnerFen: '对方应付金额',
  apiOwnerFen: '接口本人应付',
  apiPartnerFen: '接口对方应付',
  unitFen: '商品单价',
  couponFen: '个人优惠券',
}

export const DEVICE_LABELS = {
  android: 'Android',
  harmony: 'HarmonyOS',
  ios: 'iOS',
}

export const VERDICT_LABELS = {
  PASS: '通过',
  FAIL: '失败',
  BLOCKED: '阻断',
  INCONCLUSIVE: '待定',
  NOT_RUN: '未执行',
  PARTIAL: '部分通过',
}

export const STATUS_LABELS = {
  queued: '排队中',
  running: '执行中',
  done: '已完成',
  failed: '失败',
  blocked: '阻断',
  cancelled: '已取消',
}

export const PHASE_LABELS = {
  planning: '等待规划',
  'planning-active': 'AI 规划中',
  executing: '执行中',
  reviewing: '盲审中',
  complete: '已完成',
  failed: '已中止',
}

export const ROLE_LABELS = {
  plan: '规划',
  review: '盲审',
  report: '报告',
  vision: '识图',
}

export const AI_MODE_LABELS = {
  agy: 'agy CLI（Gemini）',
  direct: '直接执行（无 AI）',
}

export const FILE_LABELS = {
  'initial.png': '操作前截图',
  'final.png': '结果截图',
}

export const DRIVER_STATE_LABELS = {
  'not-commissioned': '未接入驱动',
  ready: '已就绪',
}

export const DRIVER_DESC_LABELS = {
  android: '需先完成真机身份校验、授权、原生动作注入与日志读回后再开放自动执行。',
  harmony: '需先完成真机身份校验、授权、原生动作注入与日志读回后再开放自动执行。',
  ios: '需先完成 Xcode / WebDriverAgent 签名、真机授权与动作日志读回。',
}

export function scenarioLabel(code) {
  return SCENARIO_LABELS[code]?.title || code
}

export function scenarioDesc(code) {
  return SCENARIO_LABELS[code]?.desc || ''
}

export function verdictLabel(v) {
  return VERDICT_LABELS[v] || STATUS_LABELS[v] || v || '-'
}

export function deviceLabel(id) {
  return DEVICE_LABELS[id] || id
}

export function phaseLabel(phase) {
  return PHASE_LABELS[phase] || phase || '-'
}

export function roleLabel(role) {
  return ROLE_LABELS[role] || role || '-'
}

export function aiModeLabel(mode) {
  return AI_MODE_LABELS[mode] || mode || '-'
}

export function fileLabel(name) {
  return FILE_LABELS[name] || name
}

export function scopeLabel(note) {
  if (!note) return ''
  if (note.includes('isolated Chromium mobile viewports')) {
    return '说明：当前内置演示任务运行在隔离的 Chromium 手机尺寸模拟视口中，不是物理真机结果。'
  }
  return note
}

function fenToYuan(raw) {
  const n = Number(raw)
  return Number.isFinite(n) ? (n / 100).toFixed(2) : raw
}

export function summaryLabel(summary) {
  if (!summary) return ''
  if (summary.startsWith('All expected assertions passed on ')) {
    const m = summary.match(/on\s+([^\s(]+)/)
    const rel = m ? `（${m[1]}，模拟视口）` : '（模拟视口）'
    return `全部预期校验通过${rel}`
  }
  const parts = summary.split(/;\s*/).map(part => {
    const mm = part.match(/^([A-Za-z]+):\s*expected\s+(-?\d+|None),\s*got\s+(-?\d+|None)$/)
    if (!mm) return part
    const [, field, exp, got] = mm
    const label = FIELD_LABELS[field] || field
    if (field.endsWith('Fen')) {
      const expStr = exp === 'None' ? '无' : `${fenToYuan(exp)} 元`
      const gotStr = got === 'None' ? '无' : `${fenToYuan(got)} 元`
      return `${label}不符：预期 ${expStr}，实际 ${gotStr}`
    }
    return `${label}不符：预期 ${exp}，实际 ${got}`
  })
  return parts.join('；')
}
