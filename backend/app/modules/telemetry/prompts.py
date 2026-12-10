"""Prompt template identity: the name plus a content hash, so edits change the id."""
import hashlib


def prompt_id(name: str, text: str) -> str:
    return name + ':' + hashlib.sha256(text.encode('utf-8')).hexdigest()[:12]
