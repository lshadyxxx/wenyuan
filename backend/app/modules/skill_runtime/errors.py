"""Safe, actionable tool failures shared by execution and capability tests."""
import httpx
import httpx2
from mcp.shared.exceptions import MCPError
from mcp.types import CONNECTION_CLOSED, REQUEST_TIMEOUT


MAX_TOOL_ATTEMPTS = 3
RETRY_DELAYS = (0.25, 0.75)

TASK_BUDGET_REASONS = {
    'skill_model_budget_exhausted': '模型调用次数',
    'tool_budget_exhausted': '工具调用次数',
    'skill_active_budget_exhausted': '运行时长',
}


def task_budget_message(code, entry, parameters):
    reorder = entry is not None and entry.name == 'reorder-final-review'
    subject = '本翻单任务' if reorder else '当前任务'
    display_name = (entry.manifest or {}).get('display_name') if entry is not None else None
    selection = f'请确认已选择「{display_name}」' if display_name else '请确认已选择该 Skill'
    keyword = parameters.get('reorder_keyword') if reorder else None
    retry = f'再发送『评估 {keyword} 翻单』重新评估' if keyword else '再重新发起评估'
    return f'{subject}的累计额度已用完（{TASK_BUDGET_REASONS[code]}）。{selection}，{retry}，原任务和历史结果保留。'


def exhausted_task_budget(runtime, *, extra_model_calls=0, include_tools=True):
    limits = runtime.get('limits') or {}
    model_limit = runtime.get('model_call_limit')
    if model_limit is not None:
        used = len(runtime.get('model_dispatches', []))
        if used >= model_limit or used + extra_model_calls > model_limit:
            return 'skill_model_budget_exhausted'
    if include_tools and limits.get('tool_calls') is not None and runtime.get('tool_calls', 0) >= limits['tool_calls']:
        return 'tool_budget_exhausted'
    if limits.get('active_seconds') is not None and runtime.get('active_seconds', 0) >= limits['active_seconds']:
        return 'skill_active_budget_exhausted'
    return None


class InvocationDisabled(PermissionError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code

# category, retryable, summary, explanation, next action
ERRORS = {
    'connector_unavailable': ('connection', True, '远程服务连接失败。',
        '无法建立或维持工具服务连接。', '请检查服务运行状态和网络，恢复后重新执行任务。'),
    'tool_timeout': ('timeout', True, '远程工具响应超时。',
        '在本次调用允许的时间内未收到完整结果。', '请检查远程服务负载与网络，稍后重新执行任务。'),
    'remote_service_unavailable': ('connection', True, '远程服务暂时不可用。',
        '远程服务返回了临时故障或请求过多。', '请稍后重试，持续失败时联系服务管理员。'),
    'remote_authentication_failed': ('permission', False, '远程服务认证失败。',
        '远程服务拒绝了当前连接凭据。', '请联系管理员检查连接凭据及其有效期。'),
    'remote_permission_denied': ('permission', False, '没有权限访问远程数据或工具。',
        '远程服务拒绝了当前账号的访问请求。', '请联系管理员核对 ERP 账号映射和数据权限。'),
    'grant_revoked': ('permission', False, '当前账号没有权限执行此 Skill。',
        '账号或 Skill 授权已失效。', '请联系管理员确认账号状态及 Skill 授权。'),
    'admin_required': ('permission', False, '当前账号没有工具测试权限。',
        '直接测试工具需要有效的管理员账号。', '请使用管理员账号，或在聊天中执行已授权的 Skill。'),
    'tool_not_declared': ('permission', False, '此 Skill 未获准调用该工具。',
        '工具不在当前 Skill 声明的允许清单中。', '请联系管理员核对 Skill 的工具声明。'),
    'tool_disabled': ('permission', False, '此工具已被管理员停用。',
        '停用期间问源会阻止新的调用。', '请联系管理员在能力中心启用工具。'),
    'skill_disabled': ('permission', False, '此 Skill 已被管理员停用。',
        '停用期间无法启动或恢复此流程。', '请联系管理员在能力中心启用 Skill。'),
    'tool_write_forbidden': ('permission', False, '当前工具涉及写入，无法执行。',
        '当前业务执行仅允许已声明的只读工具。', '请使用只读工具完成查询和分析。'),
    'connector_not_configured': ('configuration', False, '远程连接尚未配置。',
        '找不到该工具对应的 MCP 服务配置。', '请联系管理员配置对应服务并重新扫描工具。'),
    'tool_unavailable': ('configuration', False, '所需工具当前不可用。',
        '工具尚未注册、已移除或扫描状态异常。', '请在能力中心检查该工具并重新扫描。'),
    'runtime_required': ('configuration', False, '工具执行环境尚未就绪。',
        '当前入口没有提供该工具需要的运行环境。', '请从聊天中的已授权 Skill 发起任务。'),
    'schema_validation_failed': ('arguments', False, '工具参数不符合要求。',
        '参数缺少必填字段或类型、取值不符合工具定义。', '请补充或修正参数后重新执行。'),
    'tool_failed': ('execution', False, '远程工具执行失败。',
        '远程工具返回了执行错误。', '请核对业务输入，必要时联系远程服务管理员。'),
    'tool_response_invalid': ('execution', False, '远程工具返回的数据格式异常。',
        '工具返回值无法按约定协议读取。', '请联系管理员检查工具返回格式与协议版本。'),
    'tool_execution_failed': ('execution', False, '工具执行发生异常。',
        '当前步骤发生了非连接类执行错误。', '请核对输入，必要时联系管理员并提供执行记录。'),
    'tool_budget_exhausted': ('timeout', False, '本次工具执行已达到时间或次数上限。',
        '剩余预算不足以继续调用工具。', '请缩小任务范围或重新发起任务。'),
    'skill_save_failed': ('storage', False, '执行记录保存失败。',
        '数据库未能确认本次执行记录已完整保存。', '请联系管理员检查数据库状态，再读取任务记录确认结果。'),
}


def tool_error(code, *, attempts=0):
    category, retryable, message, detail, suggestion = ERRORS.get(code, ERRORS['tool_execution_failed'])
    return dict(code=code, category=category, retryable=retryable, message=message,
        detail=detail, suggestion=suggestion, attempts=attempts, max_attempts=MAX_TOOL_ATTEMPTS)


def exception_code(error):
    if isinstance(error, InvocationDisabled):
        return error.code
    """Inspect structured exceptions only. Raw remote messages may contain secrets."""
    if isinstance(error, BaseExceptionGroup):
        codes = [exception_code(child) for child in error.exceptions]
        return next((code for code in codes if not tool_error(code)['retryable']), codes[0])
    if isinstance(error, (httpx.HTTPStatusError, httpx2.HTTPStatusError)):
        status = error.response.status_code
        if status == 401:
            return 'remote_authentication_failed'
        if status == 403:
            return 'remote_permission_denied'
        if status in (408, 504):
            return 'tool_timeout'
        if status == 429 or 500 <= status <= 599:
            return 'remote_service_unavailable'
        return 'tool_failed'
    if isinstance(error, (TimeoutError, httpx.TimeoutException, httpx2.TimeoutException)):
        return 'tool_timeout'
    if isinstance(error, PermissionError):
        return 'remote_permission_denied'
    if isinstance(error, (ConnectionError, EOFError, httpx.NetworkError, httpx2.NetworkError,
            httpx.RemoteProtocolError, httpx2.RemoteProtocolError)):
        return 'connector_unavailable'
    if isinstance(error, MCPError):
        if error.code == -32602:
            return 'schema_validation_failed'
        if error.code == -32601:
            return 'tool_unavailable'
        if error.code == CONNECTION_CLOSED:
            return 'connector_unavailable'
        if error.code in (408, REQUEST_TIMEOUT):
            return 'tool_timeout'
    if isinstance(error, ValueError) and error.args == ('connector_not_configured',):
        return 'connector_not_configured'
    return 'tool_execution_failed'
