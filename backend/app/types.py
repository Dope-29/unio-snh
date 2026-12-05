from pydantic import BaseModel, Field


class QueryRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=12000)


class QueryResponse(BaseModel):
    request_id: str
    answer: str
    model: str
    provider: str
    confidence: float
    decision: str
    sources: list[dict] = []
    trace: list[dict] = []
