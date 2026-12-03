class QAFailure(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message
        super().__init__(code)


def execution_error(error):
    """Expose safe categories without copying provider bodies or request data."""
    if isinstance(error, QAFailure):
        return {'code': error.code, 'message': error.message}
    if isinstance(error, TimeoutError):
        return dict(code='answer_timeout', category='timeout',
            message='回答超时，请稍后重新发起问题。',
            detail='本轮执行超过允许的等待时间。', suggestion='请稍后重试，或缩小任务范围。')
    import httpx
    import openai
    if isinstance(error, (openai.APIError, httpx.HTTPError)):
        status = getattr(error, 'status_code', None)
        if status is None and getattr(error, 'response', None) is not None:
            status = error.response.status_code
        if status in (401, 403):
            return dict(code='model_access_denied', category='permission',
                message='模型服务拒绝访问。', detail=f'模型接口返回 HTTP {status}。',
                suggestion='请联系管理员核对模型凭据及访问权限。')
        if status == 429:
            return dict(code='model_rate_limited', category='capacity',
                message='模型服务达到调用频率或额度限制。', detail='模型接口返回 HTTP 429。',
                suggestion='请稍后重试；若持续出现，请联系管理员核对模型额度和限流设置。')
        if status is not None and 400 <= status < 500 and status != 408:
            return dict(code='model_request_invalid', category='arguments',
                message='模型服务未接受本次请求。', detail=f'模型接口返回 HTTP {status}，请求参数或模型配置需要核对。',
                suggestion='请联系管理员检查模型名称、接口配置和请求格式。')
        if isinstance(error, (openai.APITimeoutError, httpx.TimeoutException)):
            return dict(code='model_timeout', category='timeout', message='模型服务响应超时。',
                detail='等待模型接口响应时超过时限。', suggestion='请稍后重试，或联系管理员检查模型服务。')
        return dict(code='model_service_unavailable', category='connection',
            message='模型服务请求失败。', detail=f'模型接口返回 HTTP {status}。' if status else '未能完成与模型服务的连接。',
            suggestion='请联系管理员检查模型地址、网络和服务状态。')
    return dict(code='answer_execution_failed', category='execution',
        message='任务执行发生程序异常，本次未完成。',
        detail='服务内部处理步骤发生异常，已停止本次执行。',
        exception_type=type(error).__name__,
        suggestion='请联系管理员并提供执行记录；管理员检查运行版本和服务日志后，再重试回答。')
