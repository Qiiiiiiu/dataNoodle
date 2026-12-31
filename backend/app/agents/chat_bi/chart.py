from __future__ import annotations

from typing import Any


def build_chart_recommendation(
    *,
    mode: str,
    dimensions: list[str],
    metrics: list[str],
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Recommend a frontend ECharts specification based on query shape."""
    if mode == "detail" or not rows:
        return {
            "chart_type": "table",
            "option": {},
            "reason": "Detail records or empty result rendered as interactive table.",
        }

    if not dimensions:
        return {
            "chart_type": "kpi_card",
            "cards": [
                {"metric": m, "value": rows[0].get(m)} for m in metrics if m in rows[0]
            ],
            "option": {},
            "reason": "Single aggregate row rendered as KPI cards.",
        }

    x_field = dimensions[0]
    x_values = [str(r.get(x_field, "")) for r in rows]
    is_time = any(kw in x_field.lower() for kw in ("date", "day", "week", "month", "time"))

    if is_time:
        series = [
            {
                "name": m,
                "type": "line",
                "smooth": True,
                "data": [r.get(m) for r in rows],
            }
            for m in metrics
        ]
        return {
            "chart_type": "line",
            "reason": "Time-series dimension detected; rendered as trend line chart.",
            "option": {
                "tooltip": {"trigger": "axis"},
                "legend": {"data": metrics},
                "xAxis": {"type": "category", "data": x_values},
                "yAxis": {"type": "value"},
                "series": series,
            },
        }

    if len(metrics) >= 2:
        m1, m2 = metrics[0], metrics[1]
        return {
            "chart_type": "bar_line",
            "reason": "Categorical dimension with 2 metrics rendered as dual-axis bar/line chart.",
            "option": {
                "tooltip": {"trigger": "axis"},
                "legend": {"data": [m1, m2]},
                "xAxis": {"type": "category", "data": x_values},
                "yAxis": [
                    {"type": "value", "name": m1},
                    {"type": "value", "name": m2},
                ],
                "series": [
                    {"name": m1, "type": "bar", "yAxisIndex": 0, "data": [r.get(m1) for r in rows]},
                    {
                        "name": m2,
                        "type": "line",
                        "yAxisIndex": 1,
                        "data": [r.get(m2) for r in rows],
                    },
                ],
            },
        }

    m1 = metrics[0]
    return {
        "chart_type": "bar",
        "reason": "Categorical breakdown with single metric rendered as bar chart.",
        "option": {
            "tooltip": {"trigger": "axis"},
            "xAxis": {"type": "category", "data": x_values},
            "yAxis": {"type": "value", "name": m1},
            "series": [{"name": m1, "type": "bar", "data": [r.get(m1) for r in rows]}],
        },
    }
