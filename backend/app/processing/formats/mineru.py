"""Existing PDF/MinerU verification declaration; no other format is enabled yet."""
from .registry import register_verified


def availability(settings):
    missing = [name for name in ("mineru_base_url", "mineru_api_key") if not getattr(settings, name)]
    return "MinerU 缺少配置：" + "、".join(missing) if missing else None


register_verified("mineru_cloud", ("pdf",), availability=availability)
