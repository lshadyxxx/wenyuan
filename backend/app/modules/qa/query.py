from app.modules.telemetry.context import span_purpose


async def rewrite_query(models, query, history, *, settings=None, diagnostics=None, summary=None):
    if not history and not summary:
        return query
    from langchain_core.messages import SystemMessage, HumanMessage
    context = str(history)
    if summary:
        from app.modules.qa.compaction import render
        context = render(summary) + '\n更早的历史问答：' + context
    messages = [SystemMessage(content='把最后的问题改写成独立可检索的问题。仅输出问题，不回答，不增加事实。历史仅用于消解指代。'),
        HumanMessage(content=context + '\n最后的问题：' + query)]
    options = {}
    if settings is not None:
        from app.integrations.models.chat_budget import inspect_budget, require_budget
        report = await inspect_budget(models, settings, messages, purpose='rewrite')
        if diagnostics is not None:
            diagnostics['rewrite_budget'] = report
        require_budget(report)
        options['max_output_tokens'] = report['output_reserved']
    with span_purpose('rewrite'):
        result = await models.invoke(messages, **options)
    text = result.content if isinstance(result.content, str) else ''
    return text.strip() if text.strip() and len(text) <= 4000 else query
