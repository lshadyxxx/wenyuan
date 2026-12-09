<script setup lang="ts">
defineProps<{ messageId: string; active: boolean; steps: Record<string, any>[]; sources: Record<string, any>[] }>()
const statusLabels: Record<string, string> = { running:'执行中', retrying:'正在重试', ran:'已完成', failed:'执行失败', timeout:'响应超时', denied:'权限不足', invalid_arg:'参数无效', capability_gap:'工具不可用' }
function tone(status: string) { return status === 'ran' ? 'ok' : ['running', 'retrying'].includes(status) ? 'busy' : 'bad' }
function elapsed(ms: number | undefined) { const value = ms || 0; return value < 1000 ? value + ' ms' : (value / 1000).toFixed(1) + ' s' }
// A failed call counts as corrected when a later call of the same tool succeeded.
function recovered(steps: Record<string, any>[], index: number) {
  const step = steps[index]
  return tone(step.status) === 'bad' && steps.slice(index + 1).some(later => later.tool === step.tool && later.status === 'ran')
}
function rowTone(steps: Record<string, any>[], index: number) { return recovered(steps, index) ? 'recovered' : tone(steps[index].status) }
function summary(steps: Record<string, any>[]) {
  const tones = steps.map((_, index) => rowTone(steps, index))
  const failed = tones.filter(value => value === 'bad').length, fixed = tones.filter(value => value === 'recovered').length
  const total = steps.reduce((sum, step) => sum + (step.elapsed_ms || 0), 0)
  return [steps.length + ' 步', failed ? failed + ' 步未成功' : '', fixed ? fixed + ' 步已自动修正' : '', '共 ' + elapsed(total)].filter(Boolean).join(' · ')
}
</script>
<template>
  <section v-if="steps.length || sources.length" class="skill-results" aria-label="业务执行与来源">
    <details v-if="steps.length" :open="active">
      <summary>执行步骤 <span class="skill-steps-summary">{{ summary(steps) }}</span></summary>
      <ol class="skill-steps">
        <li v-for="(step, index) in steps" :key="step.step_id" class="skill-step" :data-tone="rowTone(steps, index)">
          <span class="skill-step-index" aria-hidden="true">{{ index + 1 }}</span>
          <div class="skill-step-body">
            <div class="skill-step-heading">
              <span class="skill-step-name">{{ step.label }}<code v-if="step.label !== step.tool">{{ step.tool }}</code></span>
              <span class="skill-step-meta"><span v-if="(step.attempts || 0) > 1" class="skill-step-retry">重试 {{ step.attempts - 1 }} 次</span><span class="skill-step-status">{{ recovered(steps, index) ? (statusLabels[step.status] || step.status) + '，已自动修正' : statusLabels[step.status] || step.status }}</span><span class="skill-step-time">{{ elapsed(step.elapsed_ms) }}</span></span>
            </div>
            <template v-if="step.error">
              <p class="skill-step-error" role="status">{{ step.error.message }}</p>
              <details class="skill-step-detail">
                <summary>错误详情</summary>
                <dl>
                  <dt>工具</dt><dd><code>{{ step.tool }}</code></dd>
                  <dt>错误代码</dt><dd><code>{{ step.error.code }}</code></dd>
                  <template v-if="step.error.detail"><dt>说明</dt><dd>{{ step.error.detail }}</dd></template>
                  <template v-if="step.error.remote_detail"><dt>远程服务</dt><dd>{{ step.error.remote_detail }}</dd></template>
                  <template v-if="step.error.suggestion"><dt>建议</dt><dd>{{ step.error.suggestion }}</dd></template>
                </dl>
              </details>
            </template>
          </div>
        </li>
      </ol>
    </details>
    <details v-if="sources.length" class="skill-source-details" :open="active">
      <summary>业务来源 · {{ sources.length }}</summary>
      <section v-for="kind in ['erp','calc']" :key="kind" :aria-label="kind === 'erp' ? 'ERP 记录' : '计算来源'">
        <h4 v-if="sources.some(source => source.kind === kind)">{{ kind === 'erp' ? 'ERP 记录' : '计算' }}</h4>
        <article v-for="(source, index) in sources.filter(source => source.kind === kind)" :id="'source-' + messageId + '-' + source.ref + (sources.find(item => item.ref === source.ref) === source ? '' : '-' + index)" :key="source.ref + '-' + index" tabindex="-1">
          <p><strong>[{{ source.ref }}] {{ source.tool }}</strong> <span v-if="source.data_label === 'demo'" class="demo-tag">演示数据</span></p>
          <template v-if="kind === 'erp'"><p>{{ source.record_type }} · {{ source.record_id || '无记录' }}</p><p v-if="source.as_of">截至 {{ source.as_of }}</p></template>
          <template v-else><p>{{ source.formula_version }}</p><p v-if="source.excluded?.length">未计入 {{ source.excluded.join('、') }}</p><p v-if="source.warnings?.length">{{ source.warnings.join('、') }}</p><details><summary>输入与输出</summary><pre>{{ JSON.stringify({ inputs:source.inputs, outputs:source.outputs }, null, 2) }}</pre></details></template>
          <p v-if="source.truncated" role="status">结果达到存储上限，引用正文不完整。</p>
        </article>
      </section>
    </details>
  </section>
</template>
<style scoped>
.skill-results { margin:14px 0;font-size:12px;color:#435f4f; }
.skill-results > details { margin-top: 10px; }
.skill-results summary { cursor: pointer; min-height: 28px; line-height: 1.8; }
.skill-results summary:focus-visible { outline: 2px solid #176b4a; outline-offset: 3px; }
.skill-results h4 { margin:14px 0 6px; }
.skill-steps-summary { margin-left:6px;color:#6f7f75;font-variant-numeric:tabular-nums; }
.skill-steps { margin:8px 0 0;padding:0;list-style:none;border:1px solid #dce8e0;border-radius:8px;overflow:hidden; }
.skill-step { display:flex;gap:10px;padding:7px 12px;overflow-wrap:anywhere; }
.skill-step + .skill-step { border-top:1px solid #edf2ee; }
.skill-step[data-tone="bad"] { background:#fdf5f3; }
.skill-step-index { flex:none;display:grid;place-items:center;width:18px;height:18px;margin-top:1px;border-radius:50%;font-size:11px;font-variant-numeric:tabular-nums;background:#e5efe8;color:#0f6b3f; }
.skill-step[data-tone="bad"] .skill-step-index { background:#f8e0db;color:#9d3b30; }
.skill-step[data-tone="busy"] .skill-step-index, .skill-step[data-tone="recovered"] .skill-step-index { background:#fbf0dd;color:#7a4d12; }
.skill-step[data-tone="recovered"] { background:#fdfaf3; }
.skill-step[data-tone="recovered"] .skill-step-status, .skill-results .skill-step[data-tone="recovered"] .skill-step-error { color:#7a4d12; }
.skill-step-body { flex:1;min-width:0; }
.skill-step-heading { display:flex;justify-content:space-between;align-items:baseline;gap:4px 12px;flex-wrap:wrap; }
.skill-step-name { color:#294536; }
.skill-step-name code, .skill-step-detail code { font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:11px;color:#7d8c82; }
.skill-step-name code { margin-left:8px; }
.skill-step-meta { display:flex;gap:10px;align-items:baseline;color:#6f7f75;font-variant-numeric:tabular-nums;white-space:nowrap; }
.skill-step-time { min-width:48px;text-align:right; }
.skill-step[data-tone="bad"] .skill-step-status { color:#9d3b30; }
.skill-step-retry { padding:0 6px;border-radius:4px;background:#fbf0dd;color:#7a4d12; }
.skill-results .skill-step-error { margin:2px 0 0;color:#7a3a30; }
.skill-step-detail { margin-top:2px; }
.skill-step-detail summary { min-height:22px;line-height:22px;color:#6f7f75; }
.skill-step-detail dl { display:grid;grid-template-columns:auto 1fr;gap:2px 12px;margin:4px 0 2px;padding:8px 10px;border-radius:6px;background:#fff; }
.skill-step-detail dt { color:#6f7f75; }
.skill-step-detail dd { margin:0; }
.skill-results article { border:1px solid #dce8e0;border-radius:8px;padding:10px 12px;margin:6px 0;scroll-margin:20px; }
.skill-results article:focus { outline:2px solid #47805b;outline-offset:2px; }
.skill-results p { margin:4px 0;overflow-wrap:anywhere; }
.skill-results pre { white-space:pre-wrap;overflow-wrap:anywhere;max-height:360px;overflow:auto; }
.demo-tag { border-radius:4px;background:#fff2d5;color:#785400;padding:2px 5px; }
</style>
