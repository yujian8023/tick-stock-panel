# 财务 AI 分析「date is not JSON serializable」修复（2026-12-02）

## 1. 现象

财务分析页点击「AI 财务分析」，弹层直接报：

```
AI 分析失败: Object of type date is not JSON serializable
```

AI 配置与密钥均正常，个股分析等其他 AI 功能可用。

## 2. 根因

`services/financial_analyzer.py::_load_stock_financials` 从财务 parquet 读取数据后只清洗了 `float`（NaN/Inf），其余字段原样透传。polars 的 `Date` 列经 `to_dicts()` 会变成 Python `datetime.date`，随后 `_build_user_prompt` 里：

```python
data_json = json.dumps(fins, ensure_ascii=False, indent=2)
```

遇到 `period_end: datetime.date(2026, 9, 30)` 抛 `TypeError`。该异常被 `analyze_financials_stream` 外层 `except` 捕获，转成 SSE error 事件，因此前端只看到「AI 分析失败」，实际请求尚未发往模型。

同类问题在 `stock_analyzer._clean_rows` 早已处理（`date/datetime → isoformat`），财务分析器漏掉了这一步。

## 3. 修复

`_load_stock_financials` 逐字段清洗新增：

- `datetime.date / datetime.datetime` → `isoformat()` 字符串
- `decimal.Decimal` → `float`（防止后续 DuckDB 数值类型变化再次触发同类错误）
- 原有 `float` 的 NaN/Inf → `null` 逻辑不变

只改 `period_end` 等日期字段的序列化形式，不改变数值口径与提示词结构。

## 4. 验证

- 容器内 `300750.SZ`：`period_end` 读回为 `'2026-09-30'`（字符串），`_build_user_prompt` 正常生成 10,763 字符提示词。
- 部署后端后浏览器实测 `600737.SH`：AI 财务分析正常流式输出，包含核心摘要、亮点、风险提示与分项诊断表格，无 error 事件。
- 未改动前端与其他 AI 入口；`stock_analyzer` 已有相同清洗逻辑，无需重复修改。

## 5. 备注

该错误只在注入财务数据时出现，与模型配置、API Key、额度都无关。后续新增任何注入 LLM 的表格数据，都应复用同款 `date → str / Decimal → float / NaN → null` 清洗，避免再次出现「配置正常但分析失败」的误判。
