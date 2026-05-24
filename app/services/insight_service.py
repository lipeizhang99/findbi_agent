import json
from statistics import mean
from typing import Any, Dict, Iterable, List, Optional

from app.AgentLLM.llm_client import HelloAgentsLLM


class InsightService:
    def __init__(self, llm_client: Optional[HelloAgentsLLM] = None) -> None:
        self.llm_client = llm_client or self._build_llm_client()

    def build_insight(
        self,
        result_type: str,
        result_data: Dict[str, Any],
        analysis_plan: Optional[Dict[str, Any]] = None,
        prompt: Optional[str] = None,
        prompt_config: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        packet = self._build_packet(result_type, result_data, analysis_plan)
        narrative = self._generate_narrative(packet, prompt, prompt_config)
        return self._wrap(packet, narrative)

    def stream_insight(
        self,
        result_type: str,
        result_data: Dict[str, Any],
        analysis_plan: Optional[Dict[str, Any]] = None,
        prompt: Optional[str] = None,
        prompt_config: Optional[Dict[str, Any]] = None,
    ) -> Iterable[Dict[str, Any]]:
        packet = self._build_packet(result_type, result_data, analysis_plan)
        yield {"event": "packet", "data": {"summary": packet["summary"], "key_findings": packet["key_findings"], "anomalies": packet["anomalies"], "suggestions": packet["suggestions"], "stats": packet["stats"]}}
        if not self.llm_client or not self.llm_client.enabled:
            yield {"event": "done", "data": self._wrap(packet, None)}
            return

        messages = self._build_messages(packet, prompt, prompt_config)
        chunks: List[str] = []
        for chunk in self.llm_client.stream(messages, temperature=self._temperature(prompt_config)):
            chunks.append(chunk)
            yield {"event": "chunk", "data": {"text": chunk}}

        narrative = "".join(chunks).strip() or None
        yield {"event": "done", "data": self._wrap(packet, narrative)}

    def _wrap(self, packet: Dict[str, Any], narrative: Optional[str]) -> Dict[str, Any]:
        return {
            "summary": packet["summary"],
            "key_findings": packet["key_findings"],
            "anomalies": packet["anomalies"],
            "suggestions": packet["suggestions"],
            "packet": packet,
            "narrative": narrative,
        }

    def _build_packet(self, result_type: str, result_data: Dict[str, Any], analysis_plan: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        if result_type == "table":
            return self._build_table_packet(result_data, analysis_plan)
        if result_type == "chart":
            return self._build_chart_packet(result_data, analysis_plan)
        return {
            "type": "generic",
            "title": result_data.get("title"),
            "summary": "当前结果适合做基础解读。",
            "key_findings": ["系统已识别到展示结果。"],
            "anomalies": [],
            "suggestions": ["尝试转换为图表", "检查数据维度设置", "继续深入分析"],
            "stats": {},
            "analysis_plan": analysis_plan or {},
        }

    def _build_chart_packet(self, result_data: Dict[str, Any], analysis_plan: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        series = (result_data.get("series") or [{}])[0]
        values = [self._num(v) for v in series.get("data", []) if v is not None]
        x_axis = result_data.get("xAxis") or []
        max_idx = values.index(max(values)) if values else None
        min_idx = values.index(min(values)) if values else None
        max_point = self._point(x_axis, values, max_idx)
        min_point = self._point(x_axis, values, min_idx)
        trend = self._trend(values)
        growth_rate = self._growth_rate(values)
        volatility = self._volatility(values)
        summary = self._chart_summary(result_data, trend, max_point, min_point)
        return {
            "type": "chart",
            "title": result_data.get("title"),
            "summary": summary,
            "key_findings": [
                f"峰值出现在 {max_point.get('x')}，数值为 {self._fmt(max_point.get('value'))}" if max_point else "未能识别峰值。",
                f"低谷出现在 {min_point.get('x')}，数值为 {self._fmt(min_point.get('value'))}" if min_point else "未能识别低谷。",
                f"整体趋势为 {trend}，波动系数约为 {volatility:.2f}" if values else "暂无足够数据分析趋势。",
            ],
            "anomalies": self._detect_anomalies(x_axis, values),
            "suggestions": self._suggestions(trend, growth_rate, max_point, min_point),
            "stats": {
                "count": len(values),
                "total": round(sum(values), 4) if values else 0,
                "average": round(mean(values), 4) if values else 0,
                "growth_rate": round(growth_rate, 2) if growth_rate is not None else None,
                "volatility": round(volatility, 2) if values else None,
                "max_point": max_point,
                "min_point": min_point,
                "trend": trend,
            },
            "analysis_plan": analysis_plan or {},
        }

    def _build_table_packet(self, result_data: Dict[str, Any], analysis_plan: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        rows = result_data.get("rows") or []
        columns = result_data.get("columns") or []
        numeric_columns = self._numeric_columns(rows)
        anomalies: List[str] = []
        suggestions = ["检查关键指标是否存在极值", "按维度排序查看 top 数据", "尝试切换图表展示"]
        if numeric_columns:
            top_col = numeric_columns[0]
            values = [self._num(row.get(top_col)) for row in rows if row.get(top_col) is not None]
            if values:
                anomalies.append(f"{top_col} 最大值为 {self._fmt(max(values))}，最小值为 {self._fmt(min(values))}")
                suggestions.insert(0, f"重点关注 {top_col} 的高低分布")
        return {
            "type": "table",
            "title": result_data.get("title"),
            "summary": f"表格共 {len(rows)} 行，{len(columns)} 列。",
            "key_findings": [f"表格包含 {len(rows)} 条记录。", f"识别到 {len(numeric_columns)} 个数值字段。"],
            "anomalies": anomalies,
            "suggestions": suggestions,
            "stats": {"row_count": len(rows), "column_count": len(columns), "numeric_columns": numeric_columns},
            "analysis_plan": analysis_plan or {},
        }

    def _generate_narrative(self, packet: Dict[str, Any], prompt: Optional[str], prompt_config: Optional[Dict[str, Any]]) -> Optional[str]:
        if not self.llm_client or not self.llm_client.enabled:
            return None
        return self.llm_client.think(self._build_messages(packet, prompt, prompt_config), temperature=self._temperature(prompt_config))

    def _build_messages(self, packet: Dict[str, Any], prompt: Optional[str], prompt_config: Optional[Dict[str, Any]]) -> List[Dict[str, str]]:
        prompt_config = prompt_config or {}
        system_parts = [
            "你是商业智能分析助手，请基于结构化统计结果输出简洁、专业、可执行的中文解读。",
            "请严格基于输入数据推理，不要编造不存在的事实。",
            "输出应包含：总体结论、关键发现、异常点、建议动作。",
        ]
        for key, label in [("tone", "语气要求"), ("audience", "面向对象"), ("focus", "关注重点"), ("output_format", "输出格式"), ("system_prompt", "额外系统提示")]:
            value = prompt_config.get(key)
            if value:
                system_parts.append(f"{label}：{value}")

        user_parts = []
        if prompt:
            user_parts.append(f"用户自定义提示词：{prompt}")
        if prompt_config.get("user_prompt"):
            user_parts.append(f"额外要求：{prompt_config.get('user_prompt')}")
        user_parts.append("请基于以下结构化分析包进行解读：")
        user_parts.append(json.dumps(packet, ensure_ascii=False, indent=2))
        return [{"role": "system", "content": "\n".join(system_parts)}, {"role": "user", "content": "\n".join(user_parts)}]

    @staticmethod
    def _temperature(prompt_config: Optional[Dict[str, Any]]) -> float:
        if not prompt_config:
            return 0.2
        try:
            return max(0.0, min(2.0, float(prompt_config.get("temperature", 0.2))))
        except (TypeError, ValueError):
            return 0.2

    @staticmethod
    def _chart_summary(result_data: Dict[str, Any], trend: str, max_point: Dict[str, Any], min_point: Dict[str, Any]) -> str:
        title = result_data.get("title") or "图表"
        parts = [f"{title} 的整体趋势为 {trend}。"]
        if max_point:
            parts.append(f"峰值出现在 {max_point.get('x')}，数值为 {InsightService._fmt(max_point.get('value'))}。")
        if min_point:
            parts.append(f"低谷出现在 {min_point.get('x')}，数值为 {InsightService._fmt(min_point.get('value'))}。")
        return "".join(parts)

    @staticmethod
    def _suggestions(trend: str, growth_rate: Optional[float], max_point: Dict[str, Any], min_point: Dict[str, Any]) -> List[str]:
        items: List[str] = []
        if growth_rate is not None:
            items.append(f"整体增长率约为 {growth_rate:.2f}%")
        if trend == "波动上升":
            items.append("建议重点复盘高峰月份的活动、产品与渠道变化")
        elif trend == "波动下降":
            items.append("建议优先排查低谷月份的订单、库存与转化情况")
        else:
            items.append("建议结合季度、地区或产品维度进一步拆解")
        if max_point:
            items.append(f"关注峰值点 {max_point.get('x')} 的业务背景")
        if min_point:
            items.append(f"关注低谷点 {min_point.get('x')} 的业务背景")
        return items

    @staticmethod
    def _detect_anomalies(x_axis: List[Any], values: List[float]) -> List[str]:
        if len(values) < 3:
            return []
        avg_value = mean(values)
        items = []
        for idx, value in enumerate(values):
            if avg_value and abs(value - avg_value) / avg_value >= 0.35:
                label = x_axis[idx] if idx < len(x_axis) else idx
                items.append(f"{label} 的数值 {InsightService._fmt(value)} 与均值偏离较大")
        return items[:5]

    @staticmethod
    def _growth_rate(values: List[float]) -> Optional[float]:
        if len(values) < 2 or values[0] == 0:
            return None
        return ((values[-1] - values[0]) / abs(values[0])) * 100

    @staticmethod
    def _trend(values: List[float]) -> str:
        if len(values) < 2:
            return "数据不足"
        first, last, avg_value = values[0], values[-1], mean(values)
        if last > first and last > avg_value:
            return "波动上升"
        if last < first and last < avg_value:
            return "波动下降"
        return "波动平稳"

    @staticmethod
    def _volatility(values: List[float]) -> float:
        if len(values) < 2:
            return 0.0
        avg_value = mean(values)
        return 0.0 if avg_value == 0 else sum(abs(v - avg_value) for v in values) / len(values) / avg_value * 100

    @staticmethod
    def _point(x_axis: List[Any], values: List[float], index: Optional[int]) -> Dict[str, Any]:
        if index is None or index < 0 or index >= len(values):
            return {}
        return {"x": x_axis[index] if index < len(x_axis) else index, "value": values[index]}

    @staticmethod
    def _numeric_columns(rows: List[Dict[str, Any]]) -> List[str]:
        columns: List[str] = []
        for row in rows or []:
            for key, value in row.items():
                if key not in columns and isinstance(value, (int, float)) and not isinstance(value, bool):
                    columns.append(key)
        return columns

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
    def _fmt(value: Any) -> Any:
        if isinstance(value, float) and value.is_integer():
            return int(value)
        if isinstance(value, float):
            return round(value, 2)
        return value

    @staticmethod
    def _build_llm_client() -> Optional[HelloAgentsLLM]:
        try:
            return HelloAgentsLLM()
        except Exception:
            return None
