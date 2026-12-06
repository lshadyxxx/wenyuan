<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import ModalSurface from '../../components/shared/ModalSurface.vue'
import { getCapability, getGrants, saveGrants, saveBindings, testCapability, type CapabilityDetail } from '../../api/capabilities'
import { listAccounts, type Account } from '../../api/auth'
import { listKnowledgeBases, type KnowledgeBase } from '../../api/knowledgeBases'
const props = defineProps<{ entryId: string }>()
const emit = defineEmits<{ close: []; saved: [] }>()
const detail = ref<CapabilityDetail>()
const accounts = ref<Account[]>([])
const libraries = ref<KnowledgeBase[]>([])
const grants = ref<string[]>([])
const bindings = ref<string[]>([])
const values = ref<Record<string, string>>({})
const result = ref<unknown>()
const busy = ref(false)
const error = ref('')
const saved = ref(false)
const fields = computed(() => Object.entries(detail.value?.manifest?.inputSchema?.properties || {}) as [string, Record<string, any>][])
const required = computed(() => detail.value?.manifest?.inputSchema?.required || [])
onMounted(async () => {
  try {
    const value = await getCapability(props.entryId)
    detail.value = value
    if (value.source === 'skill') {
      const [users, kbs, allowed] = await Promise.all([listAccounts(), listKnowledgeBases(), getGrants(props.entryId)])
      accounts.value = users.items.filter(account => account.role !== 'admin')
      libraries.value = kbs
      grants.value = allowed.account_ids
      bindings.value = value.bound_kb_ids
    }
  } catch (cause) { error.value = cause instanceof Error ? cause.message : '读取详情失败。' }
})
async function save() {
  busy.value = true; error.value = ''
  saved.value = false
  let grantsSaved = false
  try {
    await saveGrants(props.entryId, grants.value)
    grantsSaved = true
    await saveBindings(props.entryId, bindings.value)
    saved.value = true
    emit('saved')
  } catch (cause) {
    const reason = cause instanceof Error ? cause.message : '请重试。'
    error.value = (grantsSaved ? '授权已保存，知识库绑定保存失败。' : '保存失败。') + reason
  }
  finally { busy.value = false }
}
async function test() {
  busy.value = true; error.value = ''
  try {
    const args: Record<string, unknown> = {}
    for (const [key, schema] of fields.value) {
      const value = values.value[key]
      if (!value && !required.value.includes(key)) continue
      const type = Array.isArray(schema.type) ? schema.type[0] : schema.type
      args[key] = ['number', 'integer', 'array', 'object', 'boolean'].includes(type) ? JSON.parse(value || 'null') : value
    }
    result.value = await testCapability(props.entryId, args)
  } catch (cause) { error.value = cause instanceof Error ? cause.message : '测试失败。' }
  finally { busy.value = false }
}
</script>
<template>
  <ModalSurface overlay-class="cap-result-overlay" initial-focus=".cap-dialog-close" @close="emit('close')">
    <section class="cap-result-dialog capability-detail" role="dialog" aria-modal="true" aria-labelledby="cap-detail-title">
      <header class="cap-dialog-head"><h2 id="cap-detail-title">{{ detail?.display_name || '能力详情' }}</h2><button type="button" class="cap-dialog-close" aria-label="关闭详情" @click="emit('close')">关闭</button></header>
      <p v-if="error" role="alert">{{ error }}</p>
      <p v-if="saved" role="status">授权与知识库绑定已保存。</p>
      <div v-if="detail" class="cap-result-body">
        <p v-if="detail.unavailable_reason" role="status">{{ detail.unavailable_reason }}</p>
        <p>{{ detail.status }} · {{ detail.access === 'read' ? '只读' : '写入' }} <span v-if="detail.status_reason">· {{ detail.status_reason }}</span></p>
        <template v-if="detail.source === 'skill'">
          <h3>业务步骤</h3><pre>{{ detail.body }}</pre>
          <h3>声明工具</h3><p v-for="tool in detail.tools" :key="tool.name">{{ tool.name }} · {{ tool.status }}</p>
          <fieldset><legend>授权账号</legend><label v-for="account in accounts" :key="account.id"><input v-model="grants" type="checkbox" :value="account.id">{{ account.username }}</label><p v-if="!accounts.length">暂无普通账号。管理员隐含拥有全部 Skill。</p></fieldset>
          <fieldset><legend>默认知识库</legend><label v-for="library in libraries" :key="library.id"><input v-model="bindings" type="checkbox" :value="library.id">{{ library.name }}</label></fieldset>
          <button type="button" :disabled="busy" @click="save">保存授权与绑定</button>
        </template>
        <template v-else>
          <h3>工具测试</h3><form @submit.prevent="test"><label v-for="[key, schema] in fields" :key="key">{{ schema.description || key }}{{ required.includes(key) ? ' *' : '' }}<textarea v-if="['array','object'].includes(schema.type)" v-model="values[key]" :required="required.includes(key)" rows="3"/><input v-else v-model="values[key]" :required="required.includes(key)" :aria-label="key"></label><button type="submit" :disabled="busy || !detail.executable || detail.access !== 'read' || detail.name === 'kb.search'">执行测试</button></form>
          <pre v-if="result">{{ JSON.stringify(result, null, 2) }}</pre>
        </template>
        <details v-if="detail.origin_path || detail.origin_version" class="capability-origin">
          <summary>来源与版本</summary>
          <dl>
            <template v-if="detail.origin_path"><dt>来源</dt><dd><code>{{ detail.origin_path }}</code></dd></template>
            <template v-if="detail.origin_version"><dt>版本</dt><dd><code>{{ detail.origin_version }}</code></dd></template>
          </dl>
        </details>
        <details><summary>接口定义</summary><pre>{{ JSON.stringify(detail.manifest, null, 2) }}</pre></details>
      </div>
    </section>
  </ModalSurface>
</template>
<style scoped>
.capability-detail { max-height:85vh; overflow:auto; }
.capability-detail pre { white-space:pre-wrap; overflow-wrap:anywhere; font-size:13px; line-height:1.6; }
.capability-detail h3,.capability-detail fieldset,.capability-detail details { margin-top:20px; }
.capability-detail label { display:block; margin:10px 0; }
.capability-detail input:not([type=checkbox]),.capability-detail textarea { display:block; box-sizing:border-box; width:100%; padding:8px; border:1px solid #dbe3dc; border-radius:6px; }
.capability-detail input[type=checkbox] { margin-right:8px; }
.capability-detail fieldset { border:1px solid #dbe3dc; border-radius:8px; padding:12px; }
.capability-detail button { padding:8px 14px; }
.capability-origin dl { display:grid; grid-template-columns:auto minmax(0,1fr); gap:5px 10px; }
.capability-origin dd { margin:0; overflow-wrap:anywhere; }
</style>
