"""Register HTTP routes in their existing order during staged migration."""
from fastapi import APIRouter, Depends
from app.api.auth import require_business
from app.api.v1.accounts.router import router as accounts_router

from app.api.v1.chunks.preview_router import router as chunking_router
from app.api.v1.chunks.router import router as review_router
from app.api.v1.documents.router import router as documents_router
from app.api.health import router as health_router
from app.api.v1.knowledge_bases.router import router as knowledge_bases_router
from app.api.v1.documents.parsing_router import router as parsing_router
from app.api.v1.documents.generation_router import router as generation_router
from app.api.v1.tasks.router import router as progress_router
from app.api.v1.chunks.indexing_router import router as indexing_router
from app.api.v1.conversations.router import router as conversations_router
from app.api.v1.qa.router import router as qa_router
from app.api.v1.capabilities.router import router as capabilities_router
from app.api.v1.telemetry.router import router as telemetry_router
from app.api.v1.memory.router import router as memory_router, run_router as memory_run_router

router = APIRouter()
router.include_router(knowledge_bases_router, dependencies=[Depends(require_business)])
router.include_router(health_router)
router.include_router(chunking_router, dependencies=[Depends(require_business)])
router.include_router(review_router, dependencies=[Depends(require_business)])
router.include_router(indexing_router, dependencies=[Depends(require_business)])
router.include_router(conversations_router, dependencies=[Depends(require_business)])
router.include_router(qa_router, dependencies=[Depends(require_business)])
router.include_router(memory_router, dependencies=[Depends(require_business)])
router.include_router(memory_run_router, dependencies=[Depends(require_business)])
router.include_router(documents_router, dependencies=[Depends(require_business)])
router.include_router(parsing_router, dependencies=[Depends(require_business)])
router.include_router(generation_router, dependencies=[Depends(require_business)])
router.include_router(progress_router, dependencies=[Depends(require_business)])

from app.api.v1.attachments.router import router as attachment_router
router.include_router(attachment_router, dependencies=[Depends(require_business)])

router.include_router(accounts_router)
router.include_router(capabilities_router)
# Like capabilities: no require_business; each route checks require_ready and the service scopes by role.
router.include_router(telemetry_router)
