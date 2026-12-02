"""Optional observation only: telemetry can never authorize or fail execution."""
from contextlib import contextmanager
from contextvars import ContextVar

_sink = ContextVar("flow_observer", default=None)
_tags = ContextVar("flow_observer_tags", default={})


@contextmanager
def bind_sink(callback):
    token = _sink.set(callback)
    try:
        yield
    finally:
        _sink.reset(token)


@contextmanager
def scope(**tags):
    token = _tags.set({**_tags.get(), **tags})
    try:
        yield
    finally:
        _tags.reset(token)


def capture():
    """Capture context before handing a pipe reader to an executor thread."""
    callback, tags = _sink.get(), dict(_tags.get())
    def publish(event):
        if callback is not None:
            try:
                callback({**tags, **event})
            except Exception:
                # Observers must not change a subprocess result or durable state.
                pass
    return publish


def emit(event):
    capture()(event)
