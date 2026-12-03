"""The exact persisted child body is the final embedding input. No hidden prefix."""
from app.core.indexing import DIMENSION, IndexFailure
import hashlib
import json
from functools import lru_cache
from pathlib import Path

INPUT_VERSION = 'exact-child-body-v1'
ERRORS = {
    'index_configuration': '索引模型、分词器或连接配置尚未核定，请检查配置后重试。',
    'embedding_input_too_large': '最终 Embedding 输入超过模型 token 或索引字段上限，请编辑后重新确认。',
    'embedding_unavailable': 'Embedding 服务暂时不可用，系统将保留成功进度并重试。',
    'embedding_invalid_vector': 'Embedding 返回的向量不是有效的 1024 维向量。',
    'milvus_unavailable': 'Milvus 暂时不可用，系统将保留向量并重试。',
    'milvus_schema_mismatch': '现有 Milvus 集合与本项目结构不兼容，未修改现有集合。',
    'index_verification_failed': '索引写入后读取或检索验证失败，尚未切换生效修订。',
    'index_target_changed': '确认目标或处理代次已变化，该任务已失效。',
    'index_step_unavailable': '索引处理异常，成功进度已保留，可重试。',
}

def sha(value):
    return hashlib.sha256(value).hexdigest()

def fingerprint(settings):
    value = dict(version=INPUT_VERSION, endpoint=sha(settings.embedding_model_base_url.rstrip('/').encode()),
        model=settings.embedding_model_name, tokenizer_model=settings.embedding_tokenizer_model, dimension=DIMENSION, tokenizer=settings.embedding_tokenizer_sha256.lower(),
        max_tokens=settings.embedding_model_max_tokens, max_bytes=settings.embedding_model_max_input_bytes,
        collection=settings.milvus_collection, milvus=sha(settings.milvus_uri.rstrip('/').encode()))
    return sha(json.dumps(value,sort_keys=True,separators=(',', ':')).encode())

@lru_cache(maxsize=4)
def tokenizer(path, expected):
    from tokenizers import Tokenizer
    location=Path(path)
    if not location.is_absolute():
        from app.core.config import BACKEND_DIR
        location=BACKEND_DIR/location
    raw=location.read_bytes()
    if not expected or sha(raw) != expected.lower():
        raise IndexFailure('index_configuration')
    result=Tokenizer.from_str(raw.decode('utf-8'))
    result.no_truncation();result.no_padding()
    return result

def input_tokens(text, settings):
    if settings.embedding_model_name!=settings.embedding_tokenizer_model:
        raise IndexFailure('index_configuration')
    if not all((settings.embedding_model_base_url,settings.embedding_model_name,settings.embedding_model_api_key,
                settings.milvus_uri,settings.embedding_tokenizer_path,settings.embedding_tokenizer_sha256,
                settings.embedding_model_max_tokens)):
        raise IndexFailure('index_configuration')
    try:
        count=len(tokenizer(settings.embedding_tokenizer_path,settings.embedding_tokenizer_sha256).encode(text,add_special_tokens=True).ids)
    except IndexFailure:
        raise
    except Exception:
        raise IndexFailure('index_configuration') from None
    limit=settings.embedding_model_max_input_bytes
    if not text.strip() or len(text.encode())>65535 or (limit and len(text.encode())>limit) or count>settings.embedding_model_max_tokens:
        raise IndexFailure('embedding_input_too_large')
    return count
