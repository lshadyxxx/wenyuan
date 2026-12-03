<script setup lang="ts">
defineProps<{ messageId: string; active: boolean; steps: Record<string, any>[]; sources: Record<string, any>[] }>()
const statusLabels: Record<string, string> = { running:'执行中', retrying:'正在重试', ran:'已完成', failed:'执行失败', timeout:'响应超时', denied:'权限不足', invalid_arg:'参数无效', capability_gap:'工具不可用' }
</script>
<template>
  <section v-if="steps.length || sources.length" class="skill-results" aria-label="业务执行与来源">
    <details v-if="steps.length" :open="active">
      <summary>执行步骤 · {{ steps.length }}</summary>
      <ol>
        <li v-for="step in steps" :key="step.step_id">
          <div class="skill-step-heading"><span>{{ step.label }}</span><span>{{ statusLabels[step.status] || step.status }} · {{ step.elapsed_ms || 0 }} ms</span></div>
          <p v-if="step.attempts !== undefined">已尝试 {{ step.attempts }} 次<span v-if="step.kind === 'mcp'">，最多 {{ step.max_attempts || 3 }} 次</span></p>
          <template v-if="step.error">
            <p role="status">{{ step.error.message }}</p>
            <details>
              <summary>查看错误详情</summary>
              <p>工具 {{ step.tool }}</p>
              <p>错误代码 {{ step.error.code }}</p>
              <p>{{ step.error.detail }}</p>
              <p v-if="step.error.remote_detail">远程服务说明 {{ step.error.remote_detail }}</p>
              <p>{{ step.error.suggestion }}</p>
            </details>
          </template>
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
.skill-results ol { padding-left:20px; }
.skill-results li { padding:5px 0;overflow-wrap:anywhere; }
.skill-step-heading { display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap; }
.skill-results article { border:1px solid #dce8e0;border-radius:8px;padding:10px 12px;margin:6px 0;scroll-margin:20px; }
.skill-results article:focus { outline:2px solid #47805b;outline-offset:2px; }
.skill-results p { margin:4px 0;overflow-wrap:anywhere; }
.skill-results pre { white-space:pre-wrap;overflow-wrap:anywhere;max-height:360px;overflow:auto; }
.demo-tag { border-radius:4px;background:#fff2d5;color:#785400;padding:2px 5px; }
</style>
