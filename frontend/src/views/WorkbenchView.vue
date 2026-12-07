<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <button
              v-if="meta.key === 'pest_control'"
              class="link"
              type="button"
              :data-testid="`detail-${row.id}`"
              @click="openDetail(row)"
            >
              轮次详情
            </button>
            <button
              v-if="meta.key === 'risk_assess'"
              class="link"
              type="button"
              :data-testid="`risk-detail-${row.id}`"
              @click="openDetail(row)"
            >
              处置核对
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <!-- 轮次台账 / 处置核对：同一记录上分辨每轮开始、用药和控制结果 -->
    <div v-if="detailRow" class="modal-backdrop" :data-testid="`detail-modal-${meta.key}`" @click.self="detailRow = null">
      <div class="modal detail-modal">
        <header class="detail-head">
          <h3>{{ meta.key === 'pest_control' ? '防治轮次详情' : '风险处置核对' }} · {{ detailCode }}</h3>
          <button class="btn ghost" type="button" @click="detailRow = null">关闭</button>
        </header>

        <div class="detail-summary">
          <span v-for="item in detailSummary" :key="item.label" class="detail-chip">
            {{ item.label }}：{{ item.value || '—' }}
          </span>
        </div>

        <div v-if="detailRounds.length" class="round-list">
          <article
            v-for="round in detailRounds"
            :key="round.轮次"
            class="round-card"
            :class="roundClass(round)"
            :data-testid="`round-${round.轮次}`"
          >
            <header class="round-head">
              <strong>{{ round.轮次 }} · {{ round.状态 }}</strong>
              <span class="round-time">开始 {{ round.开始时间 || '—' }}</span>
            </header>
            <p class="round-line">
              <span>用药：</span>
              <span v-if="roundMedication(round).length">
                <em v-for="med in roundMedication(round)" :key="med.记录编号" class="med-chip">
                  {{ med.区段 }}｜{{ med.用药 }}｜{{ med.时间 }}
                </em>
              </span>
              <span v-else class="muted">待用药</span>
            </p>
            <p class="round-line">
              <span>控制：</span>
              <span v-if="roundControl(round)">
                {{ roundControl(round)?.结果 }}｜凭据 {{ roundControl(round)?.凭据编号 }}｜确认 {{ roundControl(round)?.确认时间 }}
              </span>
              <span v-else class="muted">尚无正式控制结果</span>
            </p>
            <p v-if="round.来源接档" class="round-line muted">
              接档自 {{ round.来源接档.原轮次 }}（{{ round.来源接档.接档编号 }}，{{ round.来源接档.接档时间 }}）
            </p>
            <p v-if="round.复发接档" class="round-line muted">
              已接档至 {{ round.复发接档.目标轮次 }}（{{ round.复发接档.接档编号 }}，{{ round.复发接档.接档时间 }}）
            </p>
            <p v-if="round.回执历史?.length" class="round-line">
              <span>回执历史：</span>
              <span v-for="receipt in round.回执历史" :key="receipt.回执编号" class="receipt-chip" :class="{ late: receipt.状态 === '迟到' }">
                {{ receipt.回执编号 }}｜{{ receipt.状态 || (receipt.生效 ? '生效' : '留档') }}｜{{ receipt.收到时间 || receipt.提交时间 || '—' }}
              </span>
            </p>
            <p v-if="round.风险处置证明?.length" class="round-line">
              <span>风险处置证明：</span>
              <span v-for="proof in round.风险处置证明" :key="proof.证明编号">
                {{ proof.证明编号 }}（{{ proof.控制凭据 }}，{{ proof.记录时间 }}）
              </span>
            </p>
            <p v-if="round.复发报告" class="round-line muted">
              复发报告：{{ round.复发报告.报告时间 }} · {{ round.复发报告.说明 }}
            </p>
          </article>
        </div>

        <div v-if="detailWork.length" class="round-list">
          <h4>现场作业</h4>
          <article v-for="work in detailWork" :key="work.作业编号" class="round-card">
            <header class="round-head">
              <strong>{{ work.作业编号 }} · {{ work.批准状态 || work.状态 }}</strong>
              <span class="round-time">批准依据 {{ work.批准依据 || '—' }}</span>
            </header>
            <p v-for="(segment, name) in work.区段明细 || {}" :key="name" class="round-line">
              {{ name }}：{{ segment.状态 }}
              <span v-if="segment.轮次" class="muted">（{{ segment.轮次 }}）</span>
              <span v-if="segment.关闭依据" class="muted"> · 关闭依据 {{ segment.关闭依据 }}</span>
            </p>
            <p v-if="work.指派?.length" class="round-line">
              <span>有效指派：</span>
              <span v-for="assignment in work.指派" :key="assignment.指派编号" class="receipt-chip" :class="{ late: assignment.状态 !== '有效' }">
                {{ assignment.区段 }}｜{{ assignment.轮次 }}｜{{ assignment.状态 }}
              </span>
            </p>
          </article>
        </div>

        <div v-if="meta.key === 'risk_assess'" class="round-list">
          <h4>关联防治轮次（处置前核对）</h4>
          <p v-if="!detailRounds.length" class="muted">该评估未关联有轮次台账的防治记录。</p>
          <p v-else class="round-line muted">
            正在处置：{{ detailRow?.关联防治 || '—' }} {{ detailRow?.处置轮次 || '—' }}；
            控制依据 {{ detailRow?.控制依据 || '—' }}；
            受控区段 {{ formatList(detailRow?.受控区段) }}；
            未执行区段 {{ formatList(detailRow?.未执行区段) }}。
          </p>
        </div>

        <div class="page-actions detail-actions">
          <RouterLink v-if="meta.key === 'pest_control'" class="btn" :to="{ path: '/risk_assess', query: { from_pest: detailCode, 防治编号: detailCode } }">
            跳转风险评估处置
          </RouterLink>
          <RouterLink v-if="meta.key === 'risk_assess'" class="btn" :to="riskReturnLink">
            返回原防治列表核对
          </RouterLink>
        </div>
      </div>
    </div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import { fetchJson } from '@/api/client'
import type { EntryRow } from '@/data/types'

type RoundRow = {
  轮次: string
  状态: string
  开始时间?: string
  用药记录?: { 记录编号?: string; 区段?: string; 用药?: string; 时间?: string }[]
  控制结果?: { 结果: string; 凭据编号: string; 确认时间: string } | null
  来源接档?: { 原轮次: string; 接档编号: string; 接档时间: string } | null
  复发接档?: { 目标轮次: string; 接档编号: string; 接档时间: string } | null
  回执历史?: { 回执编号: string; 状态?: string; 生效?: boolean; 收到时间?: string; 提交时间?: string }[]
  风险处置证明?: { 证明编号: string; 控制凭据: string; 记录时间: string }[]
  复发报告?: { 报告时间: string; 说明: string } | null
}

type DetailRow = EntryRow & {
  轮次?: RoundRow[]
  现场作业?: {
    作业编号: string
    批准状态?: string
    批准依据?: string
    状态?: string
    区段明细?: Record<string, { 状态?: string; 轮次?: string; 关闭依据?: string }>
    指派?: { 指派编号: string; 区段: string; 轮次: string; 状态: string }[]
  }[]
  关联防治?: string
  处置轮次?: string
  控制依据?: string
  受控区段?: string[]
  未执行区段?: string[]
}

const props = defineProps<{ moduleKey: string }>()
const route = useRoute()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const detailRow = ref<DetailRow | null>(null)
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

const detailCode = computed(() => {
  if (!detailRow.value) return ''
  return String(detailRow.value['防治编号'] ?? detailRow.value['评估编号'] ?? detailRow.value.id)
})
const detailRounds = computed(() => detailRow.value?.轮次 ?? [])
const detailWork = computed(() => detailRow.value?.现场作业 ?? [])
const detailSummary = computed(() => {
  if (!detailRow.value) return []
  if (meta.key === 'pest_control') {
    return [
      { label: '当前轮次', value: String(detailRow.value['当前轮次'] ?? '—') },
      { label: '可办轮次', value: String(detailRow.value['可办轮次'] ?? '无') },
      { label: '控制凭据', value: String(detailRow.value['控制凭据'] ?? '无') },
      { label: '当前轮用药', value: String(detailRow.value['当前轮用药'] ?? '待用药') },
    ]
  }
  return [
    { label: '绑定防治', value: String(detailRow.value['关联防治'] ?? '—') },
    { label: '处置轮次', value: String(detailRow.value['处置轮次'] ?? '—') },
    { label: '控制依据', value: String(detailRow.value['控制依据'] ?? '—') },
    { label: '受控区段', value: formatList(detailRow.value['受控区段']) },
  ]
})
const riskReturnLink = computed(() => {
  const code = detailRow.value?.['关联防治']
  return code
    ? { path: '/pest_control', query: { 防治编号: String(code) } }
    : { path: '/pest_control' }
})

function roundMedication(round: RoundRow) {
  return round.用药记录 ?? []
}

function roundControl(round: RoundRow) {
  return round.控制结果 ?? null
}

function roundClass(round: RoundRow) {
  return {
    controlled: round.状态 === '已控制',
    recurring: round.状态 === '反复发生',
    active: round.状态 === '防治中',
  }
}

function formatList(value: unknown) {
  if (Array.isArray(value)) return value.join('、') || '无'
  return value ? String(value) : '无'
}

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function openDetail(row: EntryRow) {
  errorMessage.value = ''
  try {
    detailRow.value = await fetchJson<DetailRow>(`/api/${meta.key}/${row.id}`)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '详情读取失败'
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(() => {
  const pestCode = route.query['from_pest'] ?? route.query['防治编号']
  if (pestCode) filters.value['防治编号'] = String(pestCode)
  void reload()
})
</script>

<style scoped>
.detail-modal { width: min(760px, 100%); }
.detail-head { display: flex; justify-content: space-between; align-items: center; }
.detail-summary { display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0 12px; }
.detail-chip { background: #eef4f2; border: 1px solid var(--border); border-radius: 999px; padding: 4px 10px; font-size: 12px; }
.round-list { display: flex; flex-direction: column; gap: 10px; margin-bottom: 12px; }
.round-card { border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; background: #fff; }
.round-card.controlled { border-left: 4px solid #22c55e; }
.round-card.recurring { border-left: 4px solid #f59e0b; }
.round-card.active { border-left: 4px solid #3b82f6; }
.round-head { display: flex; justify-content: space-between; font-size: 14px; margin-bottom: 6px; }
.round-time { color: var(--muted); font-size: 12px; }
.round-line { font-size: 13px; margin: 4px 0; display: flex; flex-wrap: wrap; gap: 6px; align-items: baseline; }
.med-chip, .receipt-chip { background: #f6f8fb; border: 1px solid var(--border); border-radius: 6px; padding: 2px 8px; font-size: 12px; font-style: normal; }
.receipt-chip.late { background: #fff4e5; border-color: #f59e0b; }
.muted { color: var(--muted); }
.detail-actions { margin-top: 8px; }
</style>
