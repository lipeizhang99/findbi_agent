from typing import Any, Dict

from app.clients.rsbi_client import RsbiClient
from app.core.config import settings
from app.schemas.chat import AgentIntent, AgentResponse, ChatRequest
from app.services.executor_service import PlanExecutorService
from app.services.insight_service import InsightService
from app.services.metadata_service import MetadataService


class AgentService:
    def __init__(self, rsbi_client: RsbiClient, metadata_service: MetadataService, executor_service: PlanExecutorService, insight_service: InsightService) -> None:
        self.rsbi_client = rsbi_client
        self.metadata_service = metadata_service
        self.executor_service = executor_service
        self.insight_service = insight_service

    def detect_intent(self, message: str) -> AgentIntent:
        text = message.strip().lower()
        if any(k in text for k in ["解读", "分析结果", "ai解读", "insight", "interpret"]):
            return AgentIntent.INSIGHT
        if any(k in text for k in ["数据集", "dataset", "有哪些表", "有哪些数据"]):
            if any(k in text for k in ["配置", "字段", "结构", "元数据", "schema"]):
                return AgentIntent.DATASET_CONFIG
            return AgentIntent.DATASET_LIST
        if any(k in text for k in ["计划", "分析", "趋势", "排名", "排行", "占比", "图", "chart", "可视化"]):
            return AgentIntent.ANALYSIS_PLAN
        if any(k in text for k in ["报表", "报告", "dashboard", "看板"]):
            return AgentIntent.REPORT_GENERATE
        if any(k in text for k in ["表格", "查询", "明细", "列表", "table"]):
            return AgentIntent.TABLE_QUERY
        return AgentIntent.GENERAL_CHAT

    def chat(self, request: ChatRequest) -> AgentResponse:
        action = request.context.get("action")
        analysis_plan = request.context.get("analysis_plan")

        if action in {"generate_chart", "generate_table"} and isinstance(analysis_plan, dict):
            title = request.context.get("title") or request.message
            return self.executor_service.execute(action, analysis_plan, title)

        if action in {"interpret_chart", "interpret_table", "interpret_plan"}:
            return self._interpret(request, action)

        intent = self.detect_intent(request.message)
        try:
            if intent == AgentIntent.DATASET_LIST:
                return self._dataset_list(intent)
            if intent == AgentIntent.DATASET_CONFIG:
                return self._dataset_config(request, intent)
            if intent == AgentIntent.ANALYSIS_PLAN:
                return self._analysis_plan(request, intent)
            if intent == AgentIntent.TABLE_QUERY:
                return self._table_query(request, intent)
            if intent == AgentIntent.CHART_QUERY:
                return self._chart_query(request, intent)
            if intent == AgentIntent.REPORT_GENERATE:
                return self._report_plan(request, intent)
            if intent == AgentIntent.INSIGHT:
                return self._interpret(request, "interpret_chart")
            return self._general_chat(intent)
        except RuntimeError as exc:
            return AgentResponse(success=False, type="error", message=str(exc), metadata=self._base_metadata(intent), suggestions=["确认 rsbi-os 后端已启动", "检查 RSBI_USERNAME 和 RSBI_PASSWORD", "检查 RSBI_BASE_URL"])

    def _interpret(self, request: ChatRequest, action: str) -> AgentResponse:
        result_type = request.context.get("result_type")
        result_data = request.context.get("result_data")
        analysis_plan = request.context.get("analysis_plan") or {}

        if not isinstance(result_data, dict):
            if action == "interpret_chart":
                result_type = "chart"
                result_data = request.context.get("chart_result") or request.context.get("data") or {}
            elif action == "interpret_table":
                result_type = "table"
                result_data = request.context.get("table_result") or request.context.get("data") or {}
            else:
                result_type = "chart"
                result_data = request.context.get("chart_result") or request.context.get("table_result") or request.context.get("data") or {}

        prompt = request.prompt or request.context.get("prompt")
        prompt_config = request.prompt_config or request.context.get("prompt_config") or {}
        insight = self.insight_service.build_insight(result_type or "chart", result_data if isinstance(result_data, dict) else {}, analysis_plan, prompt, prompt_config)
        return AgentResponse(
            success=True,
            type="insight",
            message=insight.get("narrative") or insight.get("summary") or "已完成图表解读。",
            data=insight,
            metadata={**self._base_metadata(AgentIntent.INSIGHT), "result_type": result_type},
            suggestions=insight.get("suggestions", []),
        )

    def _dataset_list(self, intent: AgentIntent) -> AgentResponse:
        datasets = self.metadata_service.list_datasets(refresh=True)
        data = [{"id": item.dataset_id, "name": item.name, "datasource_id": item.datasource_id, "raw": item.raw} for item in datasets]
        return AgentResponse(success=True, type="dataset_list", message="已获取并缓存当前 BI 系统中的数据集列表。", data=data, metadata=self._base_metadata(intent), suggestions=["分析每月销售额趋势", "查看某个数据集字段", "生成地区销售额排名"])

    def _dataset_config(self, request: ChatRequest, intent: AgentIntent) -> AgentResponse:
        if not request.dataset_id:
            return AgentResponse(success=False, type="need_more_info", message="请先提供 dataset_id，Agent 才能读取对应数据集的字段配置。", metadata=self._base_metadata(intent), suggestions=["先问：有哪些数据集？", "在请求中传入 dataset_id"])
        profile = self.metadata_service.get_dataset_profile(request.dataset_id, refresh=True)
        return AgentResponse(success=True, type="dataset_config", message="已获取数据集字段配置，并完成字段角色初步识别。", data={"dataset": {"id": profile.dataset_id, "name": profile.name, "datasource_id": profile.datasource_id}, "fields": [{"name": field.name, "title": field.title, "role": field.role} for field in profile.fields], "raw_config": profile.config}, metadata={**self._base_metadata(intent), "dataset_id": request.dataset_id}, suggestions=["生成表格", "生成图表", "分析字段含义"])

    def _analysis_plan(self, request: ChatRequest, intent: AgentIntent) -> AgentResponse:
        plan = self.metadata_service.build_analysis_plan(request.message, request.dataset_id)
        return AgentResponse(success=True, type="analysis_plan", message=self._build_plan_message(plan), data=plan, metadata={**self._base_metadata(intent), "dataset_id": plan.get("dataset", {}).get("id")}, suggestions=["按这个计划生成表格", "按这个计划生成图表", "换一个数据集重新分析"])

    def _table_query(self, request: ChatRequest, intent: AgentIntent) -> AgentResponse:
        dataset_id = request.dataset_id
        datasource_id = request.datasource_id
        if not dataset_id:
            plan = self.metadata_service.build_analysis_plan(request.message)
            dataset_id = plan.get("dataset", {}).get("id")
            datasource_id = plan.get("dataset", {}).get("datasource_id")
        if not dataset_id:
            return AgentResponse(success=False, type="need_more_info", message="没有找到适合查询的数据集，请先指定 dataset_id。", metadata=self._base_metadata(intent), suggestions=["先获取数据集列表", "选择一个数据集后再次查询"])
        data = self.rsbi_client.query_dataset(str(dataset_id), datasource_id)
        return AgentResponse(success=True, type="table", message="已根据识别到的数据集返回表格数据。", data=data, metadata={**self._base_metadata(intent), "dataset_id": dataset_id, "datasource_id": datasource_id}, suggestions=["生成对应图表", "查看字段配置", "继续做趋势分析"])

    def _chart_query(self, request: ChatRequest, intent: AgentIntent) -> AgentResponse:
        chart_payload = request.context.get("chart_payload")
        if chart_payload:
            data = self.rsbi_client.chart_view(chart_payload)
            return AgentResponse(success=True, type="chart", message="已调用 rsbi-os 图表接口生成图表数据。", data=data, metadata=self._base_metadata(intent), suggestions=["生成报表", "查看明细表格", "导出分析结果"])
        plan = self.metadata_service.build_analysis_plan(request.message, request.dataset_id)
        return AgentResponse(success=True, type="analysis_plan", message="已生成图表分析计划，下一步可根据该计划组装 ChartView 参数。", data=plan, metadata={**self._base_metadata(intent), "dataset_id": plan.get("dataset", {}).get("id")}, suggestions=["按这个计划生成图表", "查看字段配置", "改为表格查询"])

    def _report_plan(self, request: ChatRequest, intent: AgentIntent) -> AgentResponse:
        plan = self.metadata_service.build_analysis_plan(request.message, request.dataset_id)
        data = {"title": request.message, "base_analysis": plan, "sections": [{"type": "summary", "title": "核心结论"}, {"type": "chart", "title": "趋势/排名图表", "chart_type": plan.get("chart_type")}, {"type": "table", "title": "明细数据"}]}
        return AgentResponse(success=True, type="report_plan", message="已根据自然语言需求生成报表规划。", data=data, metadata={**self._base_metadata(intent), "dataset_id": plan.get("dataset", {}).get("id")}, suggestions=["生成趋势图", "生成排名表", "导出报表"])

    def _general_chat(self, intent: AgentIntent) -> AgentResponse:
        return AgentResponse(success=True, type="text", message="我是 FindBI-Agent v4，可以查询数据集、生成分析计划、执行图表/表格，并提供 AI 解读。", metadata=self._base_metadata(intent), suggestions=["有哪些数据集？", "分析每月销售额趋势", "生成地区销售额排名"])

    def _base_metadata(self, intent: AgentIntent) -> Dict[str, Any]:
        return {"intent": intent.value, "rsbi_base_url": settings.rsbi_base_url, "rsbi_logged_in": self.rsbi_client.is_logged_in, "cookie_names": self.rsbi_client.cookie_names()}

    @staticmethod
    def _build_plan_message(plan: Dict[str, Any]) -> str:
        dataset = plan.get("dataset") or {}
        fields = plan.get("fields") or {}
        metric = fields.get("metric") or {}
        dimension = fields.get("dimension") or {}
        chart_type = plan.get("chart_type") or "表格"
        return f"已生成分析计划：使用数据集《{dataset.get('name')}》，按 {dimension.get('title') or '维度'} 分析 {metric.get('title') or '指标'}，建议展示方式为 {chart_type}."
