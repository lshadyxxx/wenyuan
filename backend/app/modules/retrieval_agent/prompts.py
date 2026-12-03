ANALYZE = '将问题改写为独立检索问题。保留 SKU、金额、否定和时间。仅输出 JSON，字段 standalone_question、complexity（simple 或 complex）、subqueries（含 text、hyde 布尔值的数组）。简单事实只需一个子问题，多项事实分别拆分。'
HYDE = '为检索生成简短假设答案。假设文字只用于向量查询，保留问题的准确实体，不作为事实。只输出 JSON，字段 text。'
REFINE = '选择与对应问题相关的原文句子编号。只输出 JSON，字段 selected，值为输入中的句子 ID 数组。保留回答所需的限制和条件。'
JUDGE = '判断每个子问题是否有足够原文依据。只输出 JSON，字段 insufficient（子问题 ID 数组）、queries（最多两个补检索问题）。'
