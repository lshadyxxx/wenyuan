"""LangChain OpenAI-compatible embeddings, without automatic chunking or token estimation."""
import math
from app.core.indexing import DIMENSION, IndexFailure

class EmbeddingClient:
    def __init__(self, settings):
        from langchain_openai import OpenAIEmbeddings
        self.client=OpenAIEmbeddings(model=settings.embedding_model_name,
            base_url=settings.embedding_model_base_url,api_key=settings.embedding_model_api_key,
            check_embedding_ctx_length=False,chunk_size=1,max_retries=0,
            request_timeout=settings.index_request_timeout_seconds)
    def embed(self,text):
        try:
            vector=self.client.embed_documents([text])[0]
        except Exception:
            raise IndexFailure('embedding_unavailable',True) from None
        validate_vector(vector)
        return vector
    def close(self):
        client=getattr(self.client,'client',None)
        root=getattr(client,'_client',None)
        if root: root.close()

def validate_vector(vector):
    if not isinstance(vector,list) or len(vector)!=DIMENSION or not all(isinstance(x,(int,float)) and math.isfinite(x) for x in vector) or not any(vector):
        raise IndexFailure('embedding_invalid_vector')
