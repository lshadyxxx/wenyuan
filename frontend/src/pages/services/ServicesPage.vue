<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import WorkspaceTopbar from '../../components/shared/WorkspaceTopbar.vue'
import WorkspaceShell from '../../components/shared/WorkspaceShell.vue'
import AppIcon from '../../components/shared/AppIcon.vue'
import { type ServiceComponent } from '../../api/knowledgeBases'
import { useServiceReadiness } from '../../composables/useServiceReadiness'

type ComponentStatus = ServiceComponent['status']
type ServiceItem = ServiceComponent & { engines?: Record<string, ServiceComponent> }
type ServiceRow = { key: string; name: string; status: ComponentStatus; message: string; engines: Array<{ key: string; name: string; status: ComponentStatus; message: string }> }
type ServiceGroup = { key: string; title: string; note: string; items: ServiceRow[] }

const router = useRouter()
const { status, components, loadingStatus, refreshStatus } = useServiceReadiness()
const attempted = ref(false)
const failed = ref(false)
const lastUpdated = ref('')
const heading = ref<HTMLElement>()

const componentLabels: Record<string, string> = {
  database: '业务数据库', broker: '任务消息队列', worker: '离线 Worker', storage: '原文对象存储',
  parsing: '文档解析', indexing: '文档索引', qa: '知识问答',
}
const engineLabels: Record<string, string> = { mineru_cloud: 'MinerU Cloud', builtin: '内置引擎', lightweight: '轻量解析', markitdown: 'MarkItDown' }
const stateLabels: Record<ComponentStatus, string> = { ready: '就绪', unavailable: '不可用', not_configured: '未配置', not_implemented: '未接入' }
const statusOrder: ComponentStatus[] = ['ready', 'unavailable', 'not_configured', 'not_implemented']
const infrastructureKeys = ['database', 'broker', 'worker', 'storage']
const capabilityKeys = ['parsing', 'indexing', 'qa']

function labelFor(value: ComponentStatus | string) { return stateLabels[value as ComponentStatus] || value }
function itemLabel(key: string) { return componentLabels[key] || key }

function rowOf(key: string, item: ServiceItem): ServiceRow {
  const engines = item.engines && typeof item.engines === 'object'
    ? Object.entries(item.engines).map(([engineKey, engine]) => ({
      key: engineKey,
      name: engineLabels[engineKey] || engineKey,
      status: engine.status,
      message: engine.message,
    }))
    : []
  return { key, name: itemLabel(key), status: item.status, message: item.message, engines }
}

const groups = computed<ServiceGroup[]>(() => {
  const all = components.value as Record<string, ServiceItem>
  const known = new Set<string>([...infrastructureKeys, ...capabilityKeys])
  const build = (keys: string[]) => keys.filter(key => all[key]).map(key => rowOf(key, all[key]))
  const result: ServiceGroup[] = [
    { key: 'infrastructure', title: '基础设施', note: '管理、存储与后台任务依赖；就绪只表示这些基础组件可用。', items: build(infrastructureKeys) },
    { key: 'capabilities', title: '解析、索引与问答能力', note: '知识库业务链路能力，单独返回状态，不随基础设施就绪而自动可用。', items: build(capabilityKeys) },
  ]
  const extra = Object.keys(all).filter(key => !known.has(key))
  if (extra.length) result.push({ key: 'other', title: '其他组件', note: '接口返回的附加组件。', items: build(extra) })
  return result
})

const total = computed(() => Object.keys(components.value).length)
const counts = computed(() => statusOrder.map(value => ({
  value,
  label: stateLabels[value],
  count: Object.values(components.value).filter(item => item.status === value).length,
})))
const overallLabel = computed(() => status.value === 'ready' ? '基础服务就绪' : status.value === 'degraded' ? '基础服务降级' : '服务状态未知')
const overallTone = computed(() => status.value)
const lastUpdatedText = computed(() => lastUpdated.value ? `最后更新 ${lastUpdated.value}` : '尚未取得有效状态')
const loadingNote = computed(() => attempted.value ? '正在刷新服务状态…' : '正在读取服务状态…')

async function refresh() {
  if (loadingStatus.value) return
  await refreshStatus()
  attempted.value = true
  failed.value = status.value === 'unknown'
  if (!failed.value) lastUpdated.value = new Date().toLocaleTimeString('zh-CN', { hour12: false })
}

function navigate(page: string) {
  void router.push(page === 'chat' || page === 'new-chat' ? '/chat' : page === 'models' ? '/services' : page === 'tasks' ? '/tasks' : '/')
}
onMounted(() => void refresh())
</script>

<template>
  <WorkspaceShell page="models" live ui2 @navigate="navigate">
    <template #history>
      <div class="history-heading">最近对话</div>
      <button class="history-unavailable" @click="router.push('/chat')">查看已保存的对话</button>
    </template>
    <WorkspaceTopbar crumb="模型与服务状态" home-to="/services" :status="status" />

    <main class="page services-page">
      <header class="sc-page-head">
        <div class="sc-page-head-copy">
          <p class="sc-eyebrow">RUNNING STATUS</p>
          <h1 ref="heading" tabindex="-1">模型与服务状态</h1>
          <p class="sc-lead">基础服务就绪只说明管理与存储依赖可用；解析、索引和问答能力单独列在下方，并严格按接口返回值展示。</p>
        </div>
        <t-button class="sc-action" variant="outline" :loading="loadingStatus" :disabled="loadingStatus" @click="refresh">
          <template #icon><AppIcon name="refresh" :size="16" /></template>{{ loadingStatus ? '刷新中…' : '刷新状态' }}
        </t-button>
      </header>

      <p class="sc-live-note" role="status" aria-live="polite">{{ loadingStatus ? loadingNote : failed ? '服务状态读取失败，请重试。' : lastUpdatedText }}</p>

      <section v-if="!attempted && loadingStatus" class="sc-state-panel sc-state-loading" role="status">
        <AppIcon name="clock" :size="22" />
        <div><h2>正在读取服务状态</h2><p>请求尚未返回，本页不会预先显示“就绪”。</p></div>
      </section>

      <section v-else-if="failed && !total" class="sc-state-panel sc-state-unknown" role="alert">
        <AppIcon name="warning" :size="24" />
        <div>
          <h2>无法读取服务状态</h2>
          <p>本次读取没有返回可用结果，因此显示为未知。缺失值不会显示为就绪或零值。</p>
          <t-button class="sc-action" variant="outline" :loading="loadingStatus" :disabled="loadingStatus" @click="refresh">重试</t-button>
        </div>
      </section>

      <template v-else>
        <section class="sc-summary" aria-label="总体状态">
          <div class="sc-summary-main">
            <span :class="['sc-pill', overallTone]"><i />{{ overallLabel }}</span>
            <p>总体状态来自 readiness 接口。单项“就绪”不代表解析、索引或问答能力已配置或已接入。</p>
          </div>
          <dl class="sc-counts">
            <div v-for="item in counts" :key="item.value"><dt>{{ item.label }}</dt><dd>{{ item.count }}</dd></div>
          </dl>
        </section>

        <section v-for="group in groups" :key="group.key" class="sc-group" :aria-labelledby="`sc-group-${group.key}`">
          <header class="sc-group-head">
            <div><h2 :id="`sc-group-${group.key}`">{{ group.title }}</h2><p>{{ group.note }}</p></div>
            <span>{{ group.items.length }} 项</span>
          </header>
          <div v-if="group.items.length" class="sc-service-list">
            <article v-for="row in group.items" :key="row.key" class="sc-service-row">
              <h3 class="sc-service-name">{{ row.name }}</h3>
              <div class="sc-service-message">
                <p>{{ row.message }}</p>
                <ul v-if="row.engines.length" class="sc-engines" :aria-label="`${row.name}引擎状态`">
                  <li v-for="engine in row.engines" :key="engine.key">
                    <span class="sc-engine-name">{{ engine.name }}</span>
                    <span :class="['sc-pill', 'sc-pill-small', engine.status]"><i />{{ labelFor(engine.status) }}</span>
                    <span class="sc-engine-message">{{ engine.message }}</span>
                  </li>
                </ul>
              </div>
              <span :class="['sc-pill', row.status]"><i />{{ labelFor(row.status) }}</span>
            </article>
          </div>
          <p v-else class="sc-group-empty">接口未返回本组组件，状态保持未知。</p>
        </section>

        <p v-if="!total" class="sc-incomplete">接口返回了总体状态，但没有组件明细；单项能力仍视为未知。</p>
        <p class="sc-footnote">对话、Embedding（向量化）、ReRank（重排）与视觉模型使用部署配置；本页不编辑或显示密钥。</p>
      </template>
    </main>
  </WorkspaceShell>
</template>
