"""Bounded public diagnostics for nested parallel stage failures."""
from .report import redact
from .live import safe_text


def exception_details(error):
    result=[]
    def visit(item):
        if len(result)>=8: return
        if isinstance(item,BaseExceptionGroup):
            for child in item.exceptions: visit(child)
        else:
            result.append({'category':type(item).__name__,'detail':safe_text(redact(str(item)))[:1000]})
    visit(error)
    return result or [{'category':type(error).__name__,'detail':'Stage failed without diagnostic details'}]
