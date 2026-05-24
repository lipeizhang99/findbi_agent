from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from app.clients.rsbi_client import RsbiClient


@dataclass
class FieldCandidate:
    name: str
    title: str
    raw: Dict[str, Any] = field(default_factory=dict)
    role: str = "dimension"

    @property
    def search_text(self) -> str:
        return f"{self.name} {self.title}".lower()


@dataclass
class DatasetProfile:
    dataset_id: str
    name: str
    datasource_id: Optional[str] = None
    raw: Dict[str, Any] = field(default_factory=dict)
    config: Optional[Dict[str, Any]] = None
    fields: List[FieldCandidate] = field(default_factory=list)


class MetadataService:
    METRIC_KEYWORDS = ["销售额", "金额", "收入", "利润", "成本", "数量", "销量", "订单", "amt", "amount", "money", "income", "sales", "num", "qty", "count"]
    TIME_KEYWORDS = ["日期", "时间", "月份", "月", "年份", "年", "季度", "date", "time", "month", "year", "day", "quarter"]
    REGION_KEYWORDS = ["地区", "区域", "省", "省份", "城市", "市", "area", "region", "province", "city"]
    CATEGORY_KEYWORDS = ["产品", "商品", "品类", "分类", "类型", "名称", "product", "category", "type", "name"]

    def __init__(self, rsbi_client: RsbiClient) -> None:
        self.rsbi_client = rsbi_client
        self._datasets: Optional[List[DatasetProfile]] = None

    def list_datasets(self, refresh: bool = False) -> List[DatasetProfile]:
        if self._datasets is not None and not refresh:
            return self._datasets

        response = self.rsbi_client.list_datasets()
        rows = self._extract_rows(response)
        self._datasets = [self._dataset_from_raw(row) for row in rows]
        return self._datasets

    def get_dataset_profile(self, dataset_id: str, refresh: bool = False) -> DatasetProfile:
        datasets = self.list_datasets(refresh=refresh)
        profile = next((item for item in datasets if item.dataset_id == str(dataset_id)), None)
        if profile is None:
            profile = DatasetProfile(dataset_id=str(dataset_id), name=str(dataset_id))
            datasets.append(profile)

        if profile.config is None or refresh:
            config_response = self.rsbi_client.get_dataset_config(profile.dataset_id)
            config = self._extract_data(config_response)
            profile.config = config if isinstance(config, dict) else {"value": config}
            profile.fields = self._extract_fields(profile.config)
        return profile

    def build_analysis_plan(self, message: str, dataset_id: Optional[str] = None) -> Dict[str, Any]:
        profile = self._select_dataset(message, dataset_id)
        if not profile.dataset_id:
            return {
                "query_type": "unknown",
                "chart_type": self._infer_chart_type(message),
                "dataset": {"id": "", "name": profile.name, "datasource_id": None},
                "fields": {"dimension": None, "metric": None, "time": None},
                "operations": {"aggregation": None, "sort": None, "limit": None},
                "confidence": 0,
                "raw_fields_count": 0,
                "warnings": ["当前 rsbi-os 未返回可用数据集，请先在后端创建或导入数据集。"],
            }

        if profile.config is None:
            self.get_dataset_profile(profile.dataset_id)

        chart_type = self._infer_chart_type(message)
        target_role = self._infer_dimension_role(message)
        metric = self._match_field(message, profile.fields, "metric")
        dimension = self._match_field(message, profile.fields, target_role)
        time_field = self._match_field(message, profile.fields, "time")

        preferred_time_field = self._prefer_time_field(message, profile.fields, time_field)

        if chart_type == "line" and preferred_time_field:
            dimension = preferred_time_field
        if not metric:
            metric = self._first_field(profile.fields, "metric")
        if not dimension:
            dimension = self._first_field(profile.fields, "time") or self._first_field(profile.fields, "dimension")

        query_type = "chart" if chart_type else "table"
        if any(keyword in message for keyword in ["表", "表格", "明细", "列表", "查询"]):
            query_type = "table"

        return {
            "query_type": query_type,
            "chart_type": chart_type,
            "dataset": {
                "id": profile.dataset_id,
                "name": profile.name,
                "datasource_id": profile.datasource_id,
            },
            "fields": {
                "dimension": self._field_to_dict(dimension),
                "metric": self._field_to_dict(metric),
                "time": self._field_to_dict(time_field),
            },
            "operations": {
                "aggregation": "sum" if metric else None,
                "sort": "desc" if any(k in message for k in ["排名", "排行", "top", "最高", "最多"]) else None,
                "limit": 10 if any(k in message.lower() for k in ["top", "前10", "前十", "排名"]) else None,
            },
            "confidence": self._calculate_confidence(profile, dimension, metric),
            "raw_fields_count": len(profile.fields),
        }

    def _select_dataset(self, message: str, dataset_id: Optional[str]) -> DatasetProfile:
        if dataset_id:
            return self.get_dataset_profile(dataset_id)

        datasets = self.list_datasets()
        if not datasets:
            return DatasetProfile(dataset_id="", name="暂无可用数据集")

        scored = []
        text = message.lower()
        for dataset in datasets:
            score = 0
            name = dataset.name.lower()
            if dataset.dataset_id in text or name in text:
                score += 10
            for keyword in self.METRIC_KEYWORDS + self.TIME_KEYWORDS + self.REGION_KEYWORDS + self.CATEGORY_KEYWORDS:
                if keyword.lower() in text and keyword.lower() in name:
                    score += 2
            scored.append((score, dataset))
        scored.sort(key=lambda item: item[0], reverse=True)
        return scored[0][1]

    def _dataset_from_raw(self, raw: Dict[str, Any]) -> DatasetProfile:
        dataset_id = self._pick(raw, ["dsetId", "dset_id", "id", "datasetId", "dataset_id"])
        name = self._pick(raw, ["dsetName", "dset_name", "name", "datasetName", "dataset_name", "text"])
        datasource_id = self._pick(raw, ["dsid", "dsId", "datasourceId", "dataSourceId"])
        return DatasetProfile(dataset_id=str(dataset_id or name or ""), name=str(name or dataset_id or "未命名数据集"), datasource_id=str(datasource_id) if datasource_id else None, raw=raw)

    def _extract_fields(self, config: Dict[str, Any]) -> List[FieldCandidate]:
        fields: List[FieldCandidate] = []
        self._walk_config(config, fields)
        deduped: Dict[str, FieldCandidate] = {}
        for item in fields:
            key = item.name or item.title
            if key and key not in deduped:
                item.role = self._infer_field_role(item)
                deduped[key] = item
        return list(deduped.values())

    def _walk_config(self, value: Any, fields: List[FieldCandidate]) -> None:
        if isinstance(value, dict):
            name = self._pick(value, ["name", "col", "colName", "col_name", "id", "alias", "field"])
            title = self._pick(value, ["title", "dispName", "disp_name", "text", "comment", "name"])
            if name or title:
                fields.append(FieldCandidate(name=str(name or title), title=str(title or name), raw=value))
            for child in value.values():
                self._walk_config(child, fields)
        elif isinstance(value, list):
            for child in value:
                self._walk_config(child, fields)

    def _match_field(self, message: str, fields: List[FieldCandidate], role: str) -> Optional[FieldCandidate]:
        role_keywords = {
            "metric": self.METRIC_KEYWORDS,
            "time": self.TIME_KEYWORDS,
            "region": self.REGION_KEYWORDS,
            "category": self.CATEGORY_KEYWORDS,
            "dimension": self.REGION_KEYWORDS + self.CATEGORY_KEYWORDS + self.TIME_KEYWORDS,
        }.get(role, [])
        text = message.lower()
        best_score = 0
        best_field = None
        for field_item in fields:
            score = 0
            search_text = field_item.search_text
            if field_item.name.lower() in text or field_item.title.lower() in text:
                score += 8
            if field_item.role == role or (role == "dimension" and field_item.role != "metric"):
                score += 2
            for keyword in role_keywords:
                keyword = keyword.lower()
                if keyword in text and keyword in search_text:
                    score += 5
                elif keyword in search_text:
                    score += 1
            if score > best_score:
                best_score = score
                best_field = field_item
        return best_field if best_score > 0 else None

    def _first_field(self, fields: List[FieldCandidate], role: str) -> Optional[FieldCandidate]:
        return next((item for item in fields if item.role == role), None)

    def _prefer_time_field(self, message: str, fields: List[FieldCandidate], fallback: Optional[FieldCandidate]) -> Optional[FieldCandidate]:
        text = message.lower()
        if any(keyword in text for keyword in ["每月", "按月", "月份", "月度"]):
            for name in ["year_month", "month", "month_name", "month_of_year", "report_month", "stat_month"]:
                matched = next((item for item in fields if item.name.lower() == name or item.title.lower() == name), None)
                if matched:
                    return matched
        if any(keyword in text for keyword in ["每年", "按年", "年份", "年度"]):
            matched = next((item for item in fields if item.name.lower() == "year" or item.title.lower() == "year"), None)
            if matched:
                return matched
        return fallback

    def _infer_field_role(self, field_item: FieldCandidate) -> str:
        text = field_item.search_text
        if any(keyword.lower() in text for keyword in self.TIME_KEYWORDS):
            return "time"
        if any(keyword.lower() in text for keyword in self.METRIC_KEYWORDS):
            return "metric"
        if any(keyword.lower() in text for keyword in self.REGION_KEYWORDS):
            return "region"
        if any(keyword.lower() in text for keyword in self.CATEGORY_KEYWORDS):
            return "category"
        return "dimension"

    def _infer_chart_type(self, message: str) -> Optional[str]:
        text = message.lower()
        if any(k in text for k in ["趋势", "折线", "line", "每月", "按月"]):
            return "line"
        if any(k in text for k in ["占比", "比例", "饼图", "pie"]):
            return "pie"
        if any(k in text for k in ["排名", "排行", "柱状", "柱形", "bar", "top"]):
            return "bar"
        if any(k in text for k in ["图", "chart", "可视化"]):
            return "bar"
        return None

    def _infer_dimension_role(self, message: str) -> str:
        if any(k in message for k in ["地区", "区域", "省", "城市"]):
            return "region"
        if any(k in message for k in ["产品", "商品", "品类", "分类"]):
            return "category"
        if any(k in message for k in ["月份", "日期", "时间", "趋势"]):
            return "time"
        return "dimension"

    def _calculate_confidence(self, profile: DatasetProfile, dimension: Optional[FieldCandidate], metric: Optional[FieldCandidate]) -> float:
        score = 0.3
        if profile.dataset_id:
            score += 0.2
        if dimension:
            score += 0.25
        if metric:
            score += 0.25
        return round(min(score, 1.0), 2)

    @staticmethod
    def _field_to_dict(field_item: Optional[FieldCandidate]) -> Optional[Dict[str, Any]]:
        if not field_item:
            return None
        return {"name": field_item.name, "title": field_item.title, "role": field_item.role}

    @staticmethod
    def _extract_data(response: Any) -> Any:
        if isinstance(response, dict):
            return response.get("rows", response.get("data", response.get("datas", response)))
        return response

    @classmethod
    def _extract_rows(cls, response: Any) -> List[Dict[str, Any]]:
        data = cls._extract_data(response)
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
        if isinstance(data, dict):
            for key in ["rows", "data", "datas", "list"]:
                value = data.get(key)
                if isinstance(value, list):
                    return [item for item in value if isinstance(item, dict)]
        return []

    @staticmethod
    def _pick(source: Dict[str, Any], keys: List[str]) -> Any:
        for key in keys:
            if key in source and source[key] not in [None, ""]:
                return source[key]
        return None
