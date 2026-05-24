from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class AgentIntent(str, Enum):
    DATASET_LIST = "dataset_list"
    DATASET_CONFIG = "dataset_config"
    TABLE_QUERY = "table_query"
    CHART_QUERY = "chart_query"
    REPORT_GENERATE = "report_generate"
    ANALYSIS_PLAN = "analysis_plan"
    INSIGHT = "insight"
    GENERAL_CHAT = "general_chat"


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1)
    session_id: Optional[str] = None
    dataset_id: Optional[str] = None
    datasource_id: Optional[str] = None
    prompt: Optional[str] = None
    prompt_config: Dict[str, Any] = Field(default_factory=dict)
    stream: bool = False
    context: Dict[str, Any] = Field(default_factory=dict)


class AgentResponse(BaseModel):
    success: bool
    type: str
    message: str
    data: Any = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
    suggestions: List[str] = Field(default_factory=list)
