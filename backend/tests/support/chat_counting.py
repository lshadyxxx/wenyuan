"""Controlled provider counter; fixture proof is never production acceptance."""
from app.core.config import Settings
from app.integrations.models.chat_budget import digest, model_fingerprint


class ControlledChatCounter:
    async def count_input(self, messages):
        settings = getattr(self, 'settings', None) or Settings(_env_file=None)
        return dict(count=100, method='provider_exact', exact=True,
            model_fingerprint=model_fingerprint(settings), input_hash=digest(messages),
            verification=dict(model_revision='controlled-fixture-only',
                message_format='openai_chat_text_v1', evidence_sha256='f' * 64))


class CountedProvider:
    def __init__(self, config, count=100):
        self.settings, self.count = config, count
        self.inputs = []

    async def count_input(self, messages):
        from app.integrations.models.chat_budget import digest, model_fingerprint
        self.inputs.append(messages)
        return dict(count=self.count, method='provider_exact', exact=True,
            model_fingerprint=model_fingerprint(self.settings), input_hash=digest(messages),
            verification=dict(model_revision='fixture-r1', message_format='openai_chat_text_v1',
                evidence_sha256='a' * 64))
