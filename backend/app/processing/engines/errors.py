"""Public, allowlisted errors across all parser engines and transports."""
MINERU_ERROR_CODES = frozenset('''invalid_source_page invalid_layout invalid_artifact_path archive_budget_exceeded
    invalid_archive ambiguous_markdown invalid_markdown ambiguous_layout parser_step_unavailable
    document_unavailable parser_not_configured unsupported_parser_format submission_outcome_unknown
    upload_link_expired upload_outcome_unknown source_integrity_failed parser_wait_timeout provider_parse_failed provider_missing_artifact
    artifact_identity_conflict artifact_integrity_failed invalid_provider_url insecure_provider_url unsafe_provider_url
    provider_tls_error provider_dns_error provider_http_error provider_response_too_large provider_timeout provider_unavailable provider_invalid_response
    provider_document_mismatch processing_version_changed empty_draft_result saved_artifact_missing'''.split())


def mineru_error_message(code):
    return {
        'upload_link_expired': '原上传链接已过期或无法验证有效期，已停止补传；请重新导入文件',
        'provider_timeout': 'MinerU 请求超时，请检查网络后重试；上传结果不明时须先核对远端任务',
        'provider_tls_error': 'MinerU 连接的 TLS 握手或证书校验失败，请检查证书与网络代理配置',
        'provider_dns_error': '无法解析 MinerU 服务或上传服务器域名，请检查容器 DNS 配置后重试',
        'parser_not_configured': '请在服务端配置 MinerU 地址和密钥后重试',
        'parser_wait_timeout': '等待解析超时；可继续查询原任务，不会重新上传',
        'submission_outcome_unknown': '远端提交结果不明，已暂停；请核对供应商任务，不会自动重复提交',
        'upload_outcome_unknown': '文件上传结果不明，已保留远端任务；请核对后继续查询，不会重新上传',
        'provider_parse_failed': 'MinerU 报告解析失败，请核对供应商任务',
        'artifact_integrity_failed': '已保存产物校验失败，请核对对象存储',
        'processing_version_changed': '处理版本或产物已变化，请重新预览重建',
    }.get(code, '处理步骤失败，原文和已有草稿已保留；请检查错误代码后重试')


MESSAGES = {
    'encrypted_file': '不支持加密文件，请解密后重新上传',
    'file_type_mismatch': '实际文件内容与声明格式不一致，请核对原件',
    'no_text_content': '已完成识别，未发现可提取文字',
    'recognition_failed': '文字识别失败，原文已保留；可使用原引擎重试',
    'vision_not_configured': '请在服务端配置视觉模型地址、名称和密钥后重试',
    'vision_authentication_failed': '视觉模型鉴权失败，请检查服务端密钥',
    'vision_rate_limited': '视觉模型请求受限，请稍后使用原引擎重试',
    'vision_timeout': '视觉模型识别超时，可使用原引擎重试',
    'vision_invalid_output': '视觉模型返回无效识别结果，可使用原引擎重试',
    'vision_unavailable': '视觉模型服务不可用，请检查服务端配置或稍后重试',
    'unsupported_parser_engine': '所选解析引擎未接入或有效配置缺少解析路由',
    'unsupported_parser_format': '所选解析引擎不支持该格式或超出处理限制',
    'parser_not_configured': '所选解析引擎尚未就绪，请检查服务端依赖和配置后重试',
    'parser_local_timeout': '本地解析超过执行时限，已停止；可使用原引擎重试',
    'parser_local_failed': '本地解析失败，原文及所选引擎已保留；可检查后重试',
}
ERROR_CODES = MINERU_ERROR_CODES | frozenset(MESSAGES)


def public_error_message(code):
    return MESSAGES.get(code) or mineru_error_message(code)
