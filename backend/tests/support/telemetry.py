"""Route a controlled fixture model through the production span capture of ``Models``."""
from app.integrations.models.chat import Models
from app.modules.telemetry.capture import observed
from app.modules.telemetry.context import span_purpose


class Traced:
    def __init__(self, fake):
        object.__setattr__(self, 'fake', fake)

    def __getattr__(self, name):
        if name == 'verify' and hasattr(self.fake, 'verify'):
            return self._verify
        return getattr(self.fake, name)

    def __setattr__(self, name, value):
        setattr(self.fake, name, value)

    @observed('invoke')
    async def invoke(self, messages, **kwargs):
        return await self.fake.invoke(messages, **kwargs)

    @observed('invoke_tools')
    async def invoke_tools(self, messages, tools, **kwargs):
        return await self.fake.invoke_tools(messages, tools, **kwargs)

    @observed('invoke')
    async def _verify_call(self, messages, **kwargs):
        return await self.fake.verify(messages, **kwargs)

    async def _verify(self, messages, **kwargs):
        with span_purpose('verify'):
            return await self._verify_call(messages, **kwargs)

    stream = Models.stream
    _observed_stream = Models._observed_stream

    def _stream(self, messages, *, max_output_tokens=None, state=None):
        options = {} if max_output_tokens is None else {'max_output_tokens': max_output_tokens}
        return self.fake.stream(messages, **options)
