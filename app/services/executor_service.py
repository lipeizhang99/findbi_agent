from collections import defaultdict
from typing import Any, Dict, List, Optional

from app.clients.rsbi_client import RsbiClient
from app.core.config import settings
from app.schemas.chat import AgentResponse


class PlanExecutorService:
    def __init__(self, rsbi_client: RsbiClient) -> None:
        self.rsbi_client = rsbi_client

    def execute(self, action: str, plan: Dict[str, Any], title: str = "") -> AgentResponse:
        if action == "generate_chart":
            return self.execute_chart(plan, title)
        if action == "generate_table":
            return self.execute_table(plan, title)
        return AgentResponse(success=False, type="error", message=f"不支持的执行动作：{action}")

    def execute_table(self, plan: Dict[str, Any], title: str = "") -> AgentResponse:
        raw_rows = self._fetch_rows(plan)
        dimension, metric = self._resolve_keys(plan, raw_rows)
        rows = self._aggregate(raw_rows, dimension, metric, plan)
        columns = []
        if dimension:
            columns.append({"key": dimension, "title": dimension})
        if metric:
            columns.append({"key": metric, "title": metric})
        return AgentResponse(
            success=True,
            type="table",
            message="已根据分析计划生成表格数据。",
            data={"title": title or self._title(plan), "columns": columns, "rows": rows, "raw": raw_rows, "analysis_plan": plan},
            metadata=self._metadata(plan, dimension, metric),
            suggestions=["切换为图表展示", "重新选择字段", "导出表格数据"],
        )

    def execute_chart(self, plan: Dict[str, Any], title: str = "") -> AgentResponse:
        raw_rows = self._fetch_rows(plan)
        dimension, metric = self._resolve_keys(plan, raw_rows)
        rows = self._aggregate(raw_rows, dimension, metric, plan)
        x_axis = [row.get(dimension) for row in rows] if dimension else list(range(1, len(rows) + 1))
        series_name = metric or "value"
        series_data = [self._num(row.get(metric)) if metric else 0 for row in rows]
        columns = []
        if dimension:
            columns.append({"key": dimension, "title": dimension})
        if metric:
            columns.append({"key": metric, "title": metric})
        return AgentResponse(
            success=True,
            type="chart",
            message="已根据分析计划生成图表数据。",
            data={
                "title": title or self._title(plan),
                "chartType": plan.get("chart_type") or "bar",
                "xAxis": x_axis,
                "series": [{"name": series_name, "data": series_data}],
                "table": {"columns": columns, "rows": rows},
                "raw": raw_rows,
                "analysis_plan": plan,
            },
            metadata=self._metadata(plan, dimension, metric),
            suggestions=["切换为表格展示", "重新选择字段", "导出图表数据"],
        )

    def _fetch_rows(self, plan: Dict[str, Any]) -> List[Dict[str, Any]]:
        dataset = plan.get("dataset") or {}
        dataset_id = dataset.get("id")
        if not dataset_id:
            raise RuntimeError("分析计划中缺少 dataset.id，无法执行查询")
        response = self.rsbi_client.query_dataset(str(dataset_id), dataset.get("datasource_id"))
        return self._extract_rows(response)

    def _resolve_keys(self, plan: Dict[str, Any], rows: List[Dict[str, Any]]) -> tuple[Optional[str], Optional[str]]:
        fields = plan.get("fields") or {}
        dimension = self._field_name(fields.get("dimension"))
        metric = self._field_name(fields.get("metric"))
        dimension = self._prefer_month(dimension, rows, plan)
        if not metric:
            metric = self._guess_numeric(rows, {dimension} if dimension else set())
        return dimension, metric

    def _prefer_month(self, dimension: Optional[str], rows: List[Dict[str, Any]], plan: Dict[str, Any]) -> Optional[str]:
        keys = set().union(*(row.keys() for row in rows)) if rows else set()
        if plan.get("chart_type") != "line":
            return dimension
        if dimension and "month" in dimension.lower() and "day_of_month" not in dimension.lower():
            return dimension
        for key in ["year_month", "month", "month_name", "month_of_year", "report_month", "stat_month"]:
            if key in keys:
                return key
        return dimension

    def _aggregate(self, rows: List[Dict[str, Any]], dimension: Optional[str], metric: Optional[str], plan: Dict[str, Any]) -> List[Dict[str, Any]]:
        if not rows or not dimension or not metric:
            return rows
        op = str((plan.get("operations") or {}).get("aggregation") or "sum").lower()
        grouped: Dict[Any, Dict[str, float]] = defaultdict(lambda: {"sum": 0.0, "count": 0.0, "max": float("-inf"), "min": float("inf")})
        for row in rows:
            key = row.get(dimension)
            val = self._num(row.get(metric))
            grouped[key]["sum"] += val
            grouped[key]["count"] += 1
            grouped[key]["max"] = max(grouped[key]["max"], val)
            grouped[key]["min"] = min(grouped[key]["min"], val)
        result = []
        for key, item in grouped.items():
            value = item["sum"]
            if op == "avg":
                value = item["sum"] / item["count"] if item["count"] else 0
            elif op == "count":
                value = item["count"]
            elif op == "max":
                value = item["max"]
            elif op == "min":
                value = item["min"]
            result.append({dimension: self._clean_value(key), metric: self._clean_number(value)})
        return sorted(result, key=lambda row: self._sort_key(row.get(dimension)))

    def _metadata(self, plan: Dict[str, Any], dimension: Optional[str], metric: Optional[str]) -> Dict[str, Any]:
        dataset = plan.get("dataset") or {}
        return {
            "dataset_id": dataset.get("id"),
            "datasource_id": dataset.get("datasource_id"),
            "dimension_key": dimension,
            "metric_key": metric,
            "rsbi_base_url": settings.rsbi_base_url,
            "rsbi_logged_in": self.rsbi_client.is_logged_in,
            "cookie_names": self.rsbi_client.cookie_names(),
        }

    def _title(self, plan: Dict[str, Any]) -> str:
        dataset = plan.get("dataset") or {}
        fields = plan.get("fields") or {}
        dimension = fields.get("dimension") or {}
        metric = fields.get("metric") or {}
        return f"{dataset.get('name') or '数据集'} - {dimension.get('title') or '维度'} / {metric.get('title') or '指标'}"

    @staticmethod
    def _extract_rows(response: Any) -> List[Dict[str, Any]]:
        if not isinstance(response, dict):
            return []
        rows = response.get("rows")
        if isinstance(rows, list):
            return [x for x in rows if isinstance(x, dict)]
        if isinstance(rows, dict):
            for key in ["datas", "list", "data", "rows"]:
                value = rows.get(key)
                if isinstance(value, list):
                    return [x for x in value if isinstance(x, dict)]
        for key in ["datas", "data", "list"]:
            value = response.get(key)
            if isinstance(value, list):
                return [x for x in value if isinstance(x, dict)]
        return []

    @staticmethod
    def _field_name(field: Any) -> Optional[str]:
        if not isinstance(field, dict):
            return None
        value = field.get("name") or field.get("title")
        return str(value) if value else None

    @staticmethod
    def _guess_numeric(rows: List[Dict[str, Any]], excluded: set[str]) -> Optional[str]:
        for row in rows:
            for key, value in row.items():
                if key not in excluded and PlanExecutorService._is_number(value):
                    return key
        return None

    @staticmethod
    def _num(value: Any) -> float:
        if value is None:
            return 0.0
        if isinstance(value, bool):
            return float(int(value))
        if isinstance(value, (int, float)):
            return float(value)
        try:
            return float(str(value).replace(",", ""))
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _is_number(value: Any) -> bool:
        try:
            float(str(value))
            return True
        except (TypeError, ValueError):
            return False

    @staticmethod
    def _clean_value(value: Any) -> Any:
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value

    @staticmethod
    def _clean_number(value: float) -> Any:
        return int(value) if float(value).is_integer() else round(value, 4)

    @staticmethod
    def _sort_key(value: Any) -> Any:
        month_order = {"january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12}
        if isinstance(value, str) and value.lower() in month_order:
            return month_order[value.lower()]
        if isinstance(value, (int, float)):
            return value
        if isinstance(value, str) and value.isdigit():
            return int(value)
        return str(value)
