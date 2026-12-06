// Composer "+" menu regression: real ChatComposer with controlled local props, no backend calls.
import { createApp, defineComponent, h, nextTick, reactive } from 'vue'
import ChatComposer from '../src/components/chat/ChatComposer.vue'
import type { CapabilityEntry } from '../src/api/capabilities'
import type { DraftAttachment } from '../src/composables/chatUploadAttachments'
import '../src/styles/tokens.css'
import '../src/styles/workspace.css'
import '../src/styles/chat.css'

const skill = (id: string, display_name: string, executable: boolean, extra: Partial<CapabilityEntry> = {}): CapabilityEntry => ({
  id, source: 'skill', name: id, origin_path: null, origin_version: null, schema_fingerprint: null, description: executable ? `${display_name}的业务流程` : '',
  status: executable ? 'ready' : 'disabled', enabled: executable, server_id: null, access: 'read', status_reason: null, display_name, domain: null,
  executable, unavailable_reason: executable ? null : `${display_name}已停用`, missing_tools: [], required_tools: [], grant_count: 0, bound_kb_ids: [], inputs: {}, ...extra })

export function mountComposerAddMenu(host: HTMLElement) {
  const state = reactive({
    text: '', kbIds: [] as string[], skillId: '', attachments: [] as DraftAttachment[], busy: false, active: false, picks: 0, refreshes: 0,
    loading: false, error: '',
    knowledgeBases: [{ id: 'kb-a', name: '产品文档' }, { id: 'kb-b', name: '客户支持' }, { id: 'kb-c', name: '二〇二六年度华东区域渠道合作伙伴政策与返利结算说明' }],
    skills: [skill('rate', '查询汇率', false), skill('profit', '利润测算', true), skill('stock', '库存查询', true)],
  })
  const app = createApp(defineComponent({ setup: () => () => h('div', { class: 'chat-workspace', style: 'min-height:100dvh;justify-content:flex-end' }, [
    h(ChatComposer, {
      modelValue: state.text, kbIds: state.kbIds, knowledgeBases: state.knowledgeBases as any, attachments: state.attachments, now: Date.now(),
      canSend: !!state.text.trim(), busy: state.busy, active: state.active, stopping: false, notice: '',
      skillId: state.skillId, skills: state.skills, skillsLoading: state.loading, skillsError: state.error,
      'onUpdate:modelValue': (value: string) => { state.text = value },
      'onUpdate:kbIds': (ids: string[]) => { state.kbIds = ids },
      'onUpdate:skillId': (id: string) => { state.skillId = id },
      onRefreshSkills: () => { state.refreshes++ },
    }),
  ]) }))
  // The system file dialog cannot be driven from a page script; count requests instead.
  const realClick = HTMLInputElement.prototype.click
  HTMLInputElement.prototype.click = function () { if (this.type === 'file') state.picks++; else realClick.call(this) }
  app.mount(host)
  return { state, dispose() { app.unmount(); HTMLInputElement.prototype.click = realClick } }
}

export async function runComposerAddMenuRegression() {
  const checks: string[] = []
  const root = document.createElement('div')
  document.body.append(root)
  const { state, dispose } = mountComposerAddMenu(root)
  const check = (value: unknown, label: string) => { if (!value) throw new Error(label); checks.push(label) }
  const q = <T extends Element = HTMLElement>(selector: string) => root.querySelector<T>(selector)
  const trigger = () => q<HTMLButtonElement>('.composer-add-trigger')!
  const item = (label: string) => [...root.querySelectorAll<HTMLButtonElement>('[role=menuitem]')].find(node => node.querySelector('strong')?.textContent === label)!
  const key = (target: Element, name: string) => target.dispatchEvent(new KeyboardEvent('keydown', { key: name, bubbles: true, cancelable: true }))
  try {
    await nextTick()
    check(trigger().getAttribute('aria-expanded') === 'false' && !q('[role=menu]'), '默认收起')
    check(q('.composer-add-tip')?.textContent === '可添加文件、知识库和技能', '入口提示文案准确')
    trigger().focus(); trigger().click(); await nextTick()
    check(trigger().getAttribute('aria-expanded') === 'true' && !q('.composer-add-tip'), '打开后提示收起')
    check(['添加文件', '知识库', '技能'].every(label => item(label)), '一级菜单含三个入口')
    check(document.activeElement === item('添加文件'), '打开后焦点进入一级菜单')
    key(document.activeElement!, 'ArrowDown'); check(document.activeElement === item('知识库'), '方向键在一级菜单移动')
    item('知识库').click(); await nextTick()
    check(item('知识库').classList.contains('current') && q('.kb-panel'), '知识库二级列表展开并高亮类别')
    const boxes = () => [...root.querySelectorAll<HTMLInputElement>('.kb-panel input[type=checkbox]')]
    boxes()[0]!.click(); await nextTick(); boxes()[2]!.click(); await nextTick()
    check(state.kbIds.join() === 'kb-a,kb-c' && q('.kb-panel'), '多选知识库立即更新且列表保持打开')
    check(root.querySelectorAll('.composer-tag').length === 2, '输入框底部显示知识库标签')
    key(document.activeElement!, 'Escape'); await nextTick()
    check(!q('.kb-panel') && document.activeElement === item('知识库'), 'Esc 从二级返回一级并聚焦类别')
    key(document.activeElement!, 'Escape'); await nextTick()
    check(!q('[role=menu]') && document.activeElement === trigger(), 'Esc 再次收起菜单并返回入口')
    trigger().click(); await nextTick(); item('技能').click(); await nextTick()
    check(state.refreshes === 1, '进入技能列表时刷新目录')
    const options = () => [...root.querySelectorAll<HTMLButtonElement>('.skill-option')]
    check(options()[0]!.textContent?.includes('利润测算') && options().at(-1)!.textContent?.includes('查询汇率已停用'), '可用技能在前，停用项显示原因')
    check(document.activeElement === options()[0], '焦点落到第一个可用技能')
    options().at(-1)!.click(); await nextTick()
    check(!state.skillId && q('.skill-panel'), '不可用技能不可选')
    options()[0]!.click(); await nextTick()
    check(state.skillId === 'profit' && !q('[role=menu]') && document.activeElement === trigger(), '选中技能后收起菜单并返回入口')
    check(q('.composer-tag.skill')?.textContent?.includes('利润测算'), '技能标签显示名称')
    trigger().click(); await nextTick()
    check(item('添加文件').getAttribute('aria-disabled') === 'true' && item('添加文件').textContent?.includes('先清除技能选择'), '已选技能时添加文件置灰并提示')
    item('添加文件').click(); await nextTick()
    check(state.picks === 0, '置灰的添加文件不打开文件选择器')
    trigger().click(); await nextTick()
    q<HTMLButtonElement>('[aria-label=清除技能选择]')!.click(); await nextTick()
    check(!state.skillId && !q('.composer-tag.skill'), '清除技能标签')
    trigger().click(); await nextTick(); item('添加文件').click(); await nextTick()
    check(state.picks === 1 && !q('[role=menu]'), '添加文件打开系统选择器并收起菜单')
    state.attachments = [{ clientId: 'c1' } as DraftAttachment]; await nextTick()
    trigger().click(); await nextTick(); item('技能').click(); await nextTick()
    check(options().filter(node => node.getAttribute('aria-disabled') === 'true').length === 3 && options()[0]!.textContent?.includes('请先移除附件')
      && options().at(-1)!.textContent?.includes('查询汇率已停用'), '已有附件时技能置灰，原有不可用原因保留')
    state.attachments = []; await nextTick()
    check(options()[0]!.getAttribute('aria-disabled') === 'false', '移除附件后可选技能恢复')
    document.body.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true })); await nextTick()
    check(!q('[role=menu]'), '点击菜单外收起')
    state.skillId = 'rate'; await nextTick()
    check(q('.composer-tag.unavailable') && root.textContent?.includes('查询汇率已停用。请选择其他技能'), '已选技能变为不可用时保留标签并显示原因')
    q<HTMLButtonElement>('[aria-label="移除知识库 产品文档"]')!.click(); await nextTick()
    check(state.kbIds.join() === 'kb-c', '逐个移除知识库标签')
    state.skills = []; state.error = '读取技能列表失败'; state.skillId = ''
    trigger().click(); await nextTick(); item('技能').click(); await nextTick()
    check(q('.skill-panel [role=alert]')?.textContent?.includes('重试'), '读取失败显示重试入口')
    return { passed: checks.length, checks, kind: 'actual ChatComposer with controlled local props' }
  } finally { dispose(); root.remove() }
}
