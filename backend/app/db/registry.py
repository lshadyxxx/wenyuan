"""Explicitly register all domain models on the shared metadata."""
from app.db.base import Base
from app.modules.accounts import models as accounts
from app.modules.knowledge_bases import models as knowledge_bases
from app.modules.conversations import models as conversations
from app.modules.qa import models as qa
from app.modules.documents import models as documents
from app.modules.tasks import models as tasks
from app.modules.ingestion import models as ingestion
from app.modules.chunks import models as chunks
from app.modules.indexing import models as indexing
from app.modules.agent_runtime import models as agent_runtime
from app.modules.capabilities import models as capabilities
from app.modules.skill_runtime import models as skill_runtime
from app.modules.memory import models as memory
from app.modules.telemetry import models as telemetry

from app.modules.attachments import models as attachments
