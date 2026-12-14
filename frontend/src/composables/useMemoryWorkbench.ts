import { computed, onBeforeUnmount, onMounted, reactive, ref, shallowRef, watch } from 'vue'
import { identity } from '../api/auth'
import { ApiError } from '../api/client'
import * as api from '../api/memory'
import { filters, mergeItems } from '../utils/memoryWorkbench'

export function useMemoryWorkbench() {
  const owner = identity.value?.account.id
  const alive = ref(true)
  const notice = ref(''), problem = ref(''), busy = ref('')
  const topic = ref(''), status = ref(''), next = ref<number | null>(null)
  const exact = ref(true)
  const deleted = new Set<string>()
  const jobs = reactive(new Map<string, api.MemoryDeletion>())
  const failedJobs = reactive(new Set<string>())
  const timers = new Map<string, ReturnType<typeof setTimeout>>()
  const generations = new Map<string, number>()

  function resource<T>(read: () => Promise<T>, message: string) {
    const data = shallowRef<T>(), loading = ref(false), error = ref('')
    let sequence = 0
    function clear() { sequence++; data.value = undefined; error.value = ''; loading.value = false }
    async function load(fetch = read) {
      if (!alive.value) return
      const token = ++sequence
      loading.value = true; error.value = ''
      try {
        const value = await fetch()
        if (token === sequence && alive.value) data.value = value
      } catch (cause) {
        if (token !== sequence || !alive.value) return
        error.value = message
        return cause
      } finally { if (token === sequence) loading.value = false }
    }
    return reactive({ data, loading, error, clear, load })
  }
  const settings = resource(api.getMemorySettings, '无法读取长期记忆状态')
  const counts = resource(api.getMemoryOverview, '概览统计暂不可用')
  const topics = resource(() => api.listMemoryTopics(), '主题读取失败')
  const conflicts = resource(() => api.listMemoryConflicts(), '冲突读取失败')
  const detail = resource<api.MemoryItem>(async () => api.getMemoryItem(historyId.value), '历史与来源读取失败')
  const historyId = ref('')
  const items = resource<api.MemoryItemPage>(() => api.listMemoryItems(filters(topic.value, status.value)), '列表更新失败')
  const rows = computed(() => items.data?.items || [])
  const filtered = computed(() => !!(topic.value || status.value))
  let conflictOpened = false
  async function readCounts() {
    const error = await counts.load()
    if (error instanceof ApiError && error.status === 404) {
      exact.value = false
      if (status.value) status.value = ''
    } else if (counts.data) exact.value = true
  }
  async function readItems(more = false) {
    const offset = more ? next.value : 0
    if (offset === null) return
    const params = filters(topic.value, status.value, offset)
    await items.load(async () => {
      const page = await api.listMemoryItems(params)
      return { ...page, items: mergeItems(more ? rows.value : [], page.items).filter(row => !deleted.has(row.id) || row.status === 'deleted') }
    })
    if (!alive.value || items.loading || items.error) return
    next.value = items.data?.next_offset ?? null
    for (const row of rows.value) {
      if (row.status === 'deleted' && row.deletion_id && !jobs.has(row.deletion_id)) void poll(row.deletion_id)
    }
  }
  watch([topic, status], () => { items.clear(); next.value = null; void readItems() })
  function readConflicts() { conflictOpened = true; return conflicts.load() }
  function closeDetail() { historyId.value = ''; detail.clear() }
  async function openDetail(id: string) {
    detail.clear(); historyId.value = id
    const error = await detail.load()
    if (error instanceof ApiError && error.status === 404 && historyId.value === id) {
      closeDetail(); problem.value = '该条目已不存在。'; void readItems()
    }
  }
  async function poll(id: string, attempt = 0) {
    if (!alive.value) return
    const token = (generations.get(id) || 0) + 1
    generations.set(id, token); clearTimeout(timers.get(id)); failedJobs.delete(id)
    try {
      const job = await api.getMemoryDeletion(id)
      if (!alive.value || token !== generations.get(id)) return
      jobs.set(id, job)
      if (job.status === 'pending' && attempt < 29) timers.set(id, setTimeout(() => void poll(id, attempt + 1), 1000))
    } catch { if (alive.value && token === generations.get(id)) failedJobs.add(id) }
  }
  function refresh() {
    void readCounts(); void topics.load(); void readItems()
    if (conflictOpened) void readConflicts()
  }
  async function write<T>(key: string, send: () => Promise<T>, apply: (value: T) => void, message: string) {
    if (busy.value || !alive.value) return
    busy.value = key; notice.value = ''; problem.value = ''
    try {
      const result = await send()
      if (!alive.value) return
      apply(result); notice.value = message
      if (key !== 'settings') refresh()
      return true
    } catch (cause) {
      if (!alive.value) return
      const code = cause instanceof ApiError ? cause.status : 0
      problem.value = code === 409 ? '内容已变化或名称重复，请核对最新状态。' : code === 422 ? '请检查输入内容。' : '操作未确认，正在重新读取状态。'
      if (code !== 422) {
        if (key === 'settings') await settings.load()
        else refresh()
      }
      return false
    } finally { busy.value = '' }
  }
  function remove(item: api.MemoryItem) {
    return write(item.id, () => api.deleteMemoryItem(item.id, item.version), job => {
      deleted.add(item.id); closeDetail(); conflicts.clear()
      items.data = { items: rows.value.filter(row => row.id !== item.id), next_offset: null }
      jobs.set(job.id, job)
      if (job.status === 'pending') void poll(job.id)
    }, '记忆已删除，正文正在清理。')
  }
  function dispose() {
    alive.value = false
    for (const timer of timers.values()) clearTimeout(timer)
    timers.clear(); jobs.clear(); failedJobs.clear(); closeDetail()
    for (const source of [settings, counts, topics, items, conflicts]) source.clear()
  }
  watch(() => identity.value?.account.id, id => { if (id !== owner) dispose() }, { flush: 'sync' })
  onBeforeUnmount(dispose)
  onMounted(() => { void settings.load(); refresh() })
  return { alive, settings, counts, topics, items, rows, conflicts, detail, historyId, openDetail, closeDetail,
    jobs, failedJobs, poll, next, topic, status, filtered, exact, notice, problem, busy, refresh, readCounts,
    readItems, readConflicts, write, remove }
}
