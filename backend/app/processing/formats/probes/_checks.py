"""Small error vocabulary shared by the parent and isolated probes."""

ERRORS = {
    "invalid_file": "文件损坏、为空或内容不可读取，请使用有效文件",
    "file_type_mismatch": "文件实际类型与扩展名不符，请上传正确格式的原文件",
    "encrypted_file": "不支持加密文件，请解密后重新上传",
    "file_validation_timeout": "文件结构校验超时，请检查文件或拆分后重试",
    "archive_limits_exceeded": "Office 压缩包解压总量或条目数超过服务端限制",
    "image_pixel_limit_exceeded": "图片像素总量超过服务端限制，请缩小图片后重试",
}


class ProbeRejected(Exception):
    def __init__(self, code="invalid_file"):
        self.code = code
        super().__init__(code)
