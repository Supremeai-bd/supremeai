"""
core/observability/telemetry.py — SupremeAI OpenTelemetry Observability Hub.

Provides standardized distributed tracing, agent cycle spans, tool execution latency,
and GenAI semantic conventions (tokens/cost) without vendor lock-in.
"""
from __future__ import annotations

import contextlib
import functools
import logging
import os
from typing import Any

try:
    from opentelemetry import trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter
    OTEL_AVAILABLE = True
except ImportError:
    OTEL_AVAILABLE = False

# বাংলা মন্তব্য: GenAI semconv attribute mapping layer (issue #2255) —
# বাউন্ডেড allowlist-বহির্ভূত key এখানেই drop হয়; semconv লিটারাল কেবল genai_attrs.py-তে।
from core.observability.genai_attrs import map_genai_attributes

# বাংলা মন্তব্য: span-attribute policy স্তর (issue #1012) — তিনটি ঘোষিত নীতি;
# trace_span default generic (HTTP/orchestrator key ফিরে আসে), GenAI স্প্যানে strict allowlist।
from core.observability.attr_policy import apply_policy, sanitize_generic

_logger = logging.getLogger(__name__)

_tracer: Any | None = None


@functools.lru_cache(maxsize=32)
def _warn_telemetry_failure(operation: str, exception_type: str) -> None:
    # বাংলা: ঘনঘন span failure-এ লগ প্লাবিত নয়, সংবেদনশীল error message-ও নয়।
    _logger.warning("Telemetry %s failed (%s); tracing may be incomplete", operation, exception_type)


def resolve_otlp_traces_endpoint(
    endpoint: str | None, traces_endpoint: str | None = None
) -> str | None:
    """Resolve the exact OTLP/HTTP traces endpoint from the standard env vars.

    Per the OpenTelemetry spec, ``OTEL_EXPORTER_OTLP_ENDPOINT`` is a BASE
    endpoint — the SDK appends the signal path (``/v1/traces``). But
    ``OTLPSpanExporter(endpoint=...)`` uses its value VERBATIM, so passing the
    base URL through unchanged makes every span POST hit the wrong path
    (Grafana Cloud's OTLP gateway answers 404/405 and BatchSpanProcessor then
    silently drops the batch). ``OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`` is the
    signal-specific variable and is always used verbatim.

    Mirrors gateway/metrics_exporter.py, which already appends ``/v1/metrics``
    to the same base variable (pinned by tests/test_gateway_metrics_otlp.py).
    """
    if traces_endpoint and traces_endpoint.strip():
        return traces_endpoint.strip()
    if not endpoint or not endpoint.strip():
        return None
    base = endpoint.strip().rstrip("/")
    if not base:
        return None
    if base.endswith("/v1/traces"):
        return base
    return f"{base}/v1/traces"


class _SanitizingExporter:
    """Export-time sanitizer — সব exported span/event attribute generic পলিসিতে ছেঁকে পাঠায়।

    # বাংলা মন্তব্য (issue #1012 স্তর ৪): এটিই আসল সীমানা — auto-instrumentation,
    # raw span, get_current_span — যে পথেই span তৈরি হোক, export-এর মুহূর্তে
    # generic পলিসি প্রয়োগ হয়। ReadableSpan public constructor দিয়ে sanitized
    # copy exporter-এ পৌঁছায়; OTel SDK ছাড়া এটি নির্মিত হয়ই না (no-op)।
    """

    def __init__(self, exporter):
        self._exporter = exporter

    def export(self, spans):
        try:
            sanitized = [_sanitize_span_copy(span) for span in spans]
        except Exception as error:
            # বাংলা: sanitizer ব্যর্থ হলে fail-closed — কোনো span export হয় না (leak-নিশ্চিত)।
            _warn_telemetry_failure("export sanitize", type(error).__name__)
            from opentelemetry.sdk.trace.export import SpanExportResult

            return SpanExportResult.FAILURE
        return self._exporter.export(sanitized)

    def shutdown(self):
        try:
            return self._exporter.shutdown()
        except Exception as error:
            _warn_telemetry_failure("exporter shutdown", type(error).__name__)
            return None

    def force_flush(self, *args, **kwargs):
        try:
            return self._exporter.force_flush(*args, **kwargs)
        except Exception as error:
            _warn_telemetry_failure("exporter flush", type(error).__name__)
            return None


def _sanitize_span_copy(span):
    # বাংলা: span ও event — দুটোর attribute-ই generic পলিসিতে ছাঁকা হয়।
    from opentelemetry.sdk.trace import ReadableSpan

    clean, _dropped = sanitize_generic(dict(span.attributes or {}))
    clean_events = []
    for event in span.events or ():
        ev_clean, _ev_dropped = sanitize_generic(dict(event.attributes or {}))
        ev_new = _sanitized_event(event, ev_clean)
        clean_events.append(ev_new)
    return ReadableSpan(
        name=span.name,
        context=span.get_span_context(),
        parent=span.parent,
        resource=span.resource,
        attributes=clean,
        events=clean_events,
        links=span.links,
        kind=span.kind,
        instrumentation_scope=span.instrumentation_scope,
        start_time=span.start_time,
        end_time=span.end_time,
        status=span.status,
    )


def _sanitized_event(event, clean_attrs):
    # বাংলা: event copy — ছাঁকা attribute ও মূল timestamp/name অপরিবর্তিত।
    from opentelemetry.sdk.trace import Event

    return Event(name=event.name, attributes=clean_attrs, timestamp=event.timestamp)


def init_telemetry(service_name: str = "supremeai-agent-engine"):
    """Initialize OpenTelemetry tracer provider with OTLP or fallback console exporter."""
    global _tracer
    if _tracer is not None:
        return _tracer

    if not OTEL_AVAILABLE:
        return None

    resource = Resource.create({
        "service.name": service_name,
        "service.version": "1.0.0",
        "environment": os.getenv("SUPREMEAI_ENV", "production"),
    })
    provider = TracerProvider(resource=resource)

    # Use OTLP exporter if an endpoint is configured, else fallback to null / console
    otlp_endpoint = resolve_otlp_traces_endpoint(
        os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"),
        os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"),
    )
    if otlp_endpoint:
        try:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
            exporter = OTLPSpanExporter(endpoint=otlp_endpoint)
            # বাংলা মন্তব্য: export-time sanitizer (issue #1012 স্তর ৪) — প্রতিটি exported span/event ছাঁকা।
            exporter = _SanitizingExporter(exporter)
            provider.add_span_processor(BatchSpanProcessor(exporter))
        except Exception as exc:
            # A silently-dead exporter makes every trace vanish downstream while
            # the service looks healthy; keep the app alive but say why.
            # (Previously a bare `except Exception: pass` swallowed this.)
            _logger.warning("OTLP trace exporter init failed for %s: %s", otlp_endpoint, exc)

    trace.set_tracer_provider(provider)
    _tracer = trace.get_tracer(service_name)
    return _tracer


def get_tracer(service_name: str = "supremeai-agent-engine"):
    """Get initialized tracer instance or initialize lazily."""
    global _tracer
    if _tracer is None:
        return init_telemetry(service_name)
    return _tracer


@contextlib.contextmanager
def trace_agent_step(step_name: str, attributes: dict[str, Any] | None = None):
    """Context manager for tracing agent execution steps with GenAI conventions."""
    try:
        tracer = get_tracer()
        if tracer is not None:
            # বাংলা মন্তব্য: attributes কেবল semconv allowlist দিয়ে যায় (issue #2255) —
            # mapping None-কে {} বানায়, তাই বিদ্যমান `attributes or {}` চুক্তি অপরিবর্তিত।
            span_context = tracer.start_as_current_span(step_name, attributes=map_genai_attributes(attributes))
            span = span_context.__enter__()
    except Exception as error:
        _warn_telemetry_failure("agent span entry", type(error).__name__)
        tracer = None
    if tracer is None:
        yield None
        return

    try:
        yield span
    except BaseException as exc:
        # বাংলা: tracing failure মূল application error ঢাকতে বা suppress করতে পারবে না।
        if isinstance(exc, Exception):
            safe_span = _RealSpan(span)
            safe_span.record_exception(exc)
            safe_span.set_status(trace.StatusCode.ERROR, str(exc))
        try:
            span_context.__exit__(type(exc), exc, exc.__traceback__)
        except Exception as error:
            _warn_telemetry_failure("agent span exit", type(error).__name__)
        raise
    else:
        try:
            span_context.__exit__(None, None, None)
        except Exception as error:
            _warn_telemetry_failure("agent span exit", type(error).__name__)




class _NoOpSpan:
    """No-op span used when OpenTelemetry is unavailable."""

    def record_exception(self, exc):
        return None

    def set_status(self, *args, **kwargs):
        return None

    def set_attribute(self, *args, **kwargs):
        return None

    def end(self):
        return None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _RealSpan:
    def __init__(self, span):
        self._span = span

    def record_exception(self, exc):
        try:
            self._span.record_exception(exc)
        except Exception as error:
            _warn_telemetry_failure("record_exception", type(error).__name__)

    def set_status(self, *args, **kwargs):
        try:
            self._span.set_status(*args, **kwargs)
        except Exception as error:
            _warn_telemetry_failure("set_status", type(error).__name__)

    def set_attribute(self, *args, **kwargs):
        # বাংলা মন্তব্য: পরে-লেখা attribute-ও একই generic পলিসিতে যায় (issue #1012 AC2) —
        # key=value আকৃতি ও key=(key,value) আকৃতি দুটোই সমর্থিত।
        try:
            sanitized = _sanitize_set_attribute_args(args)
            if sanitized is None:
                return
            self._span.set_attribute(sanitized)
        except Exception as error:
            _warn_telemetry_failure("set_attribute", type(error).__name__)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _sanitize_set_attribute_args(args):
    # বাংলা: set_attribute("key", value) আর set_attribute({"k": v}) — দুই আকৃতিই পলিসি-স্তরে।
    if len(args) == 2 and isinstance(args[0], str):
        clean, _dropped = sanitize_generic({args[0]: args[1]})
        if not clean:
            return None
        return args[0], next(iter(clean.values()))
    if len(args) == 1 and isinstance(args[0], dict):
        clean, _dropped = sanitize_generic(args[0])
        return clean if clean else None
    return args if args else None


def setup_tracing(*args, **kwargs):
    """Initialize OpenTelemetry tracing; alias for init_telemetry."""
    try:
        return init_telemetry()
    except Exception as error:
        _warn_telemetry_failure("setup", type(error).__name__)
        return None


def trace_span(name, attributes=None, kind=None, policy="generic", **kwargs):
    """Flexible tracing helper usable as context manager or decorator.

    # বাংলা মন্তব্য (issue #1012): সাধারণ স্প্যানের ডিফল্ট নীতি এখন ``generic`` —
    # middleware/orchestrator-এর http.method/route, user_id/intent/provider ফিরে আসে;
    # prompt/secret-জাতীয় key denylist ও value-নিয়মে ঘোষিতভাবে drop হয়।
    # GenAI ভোকাবুলারি দরকার হলে ``trace_genai_span()`` বা ``policy="genai"``।
    """

    class _SpanCM:
        def __init__(self):
            self._span = None
            self._otel_span = None

        def __enter__(self):
            self._otel_span = None
            try:
                tracer = get_tracer()
                if tracer is None or not OTEL_AVAILABLE:
                    self._span = _NoOpSpan()
                    return self._span
                # বাংলা মন্তব্য: ঘোষিত পলিসি-স্তর দিয়ে যায় (generic/http/genai) —
                # অজানা পলিসি generic-এ পতিত হয় (fail-closed)।
                clean, _dropped = apply_policy(policy, attributes)
                span_context = tracer.start_as_current_span(name, attributes=clean)
                self._span = span_context.__enter__()
                # বাংলা: সফল enter ছাড়া context-এ exit চালানো যাবে না।
                self._otel_span = span_context
                return _RealSpan(self._span)
            except Exception as error:
                _warn_telemetry_failure("span entry", type(error).__name__)
                self._span = _NoOpSpan()
                return self._span

        def __exit__(self, exc_type, exc, tb):
            if exc is not None and hasattr(self._span, "record_exception"):
                try:
                    self._span.record_exception(exc)
                except Exception as error:
                    _warn_telemetry_failure("record_exception", type(error).__name__)
            if self._otel_span is not None:
                context, self._otel_span = self._otel_span, None
                try:
                    context.__exit__(exc_type, exc, tb)
                except Exception as error:
                    _warn_telemetry_failure("span exit", type(error).__name__)
            return False

        def __call__(self, func):
            @functools.wraps(func)
            def wrapper(*a, **k):
                with trace_span(name, attributes):
                    return func(*a, **k)
            return wrapper

    return _SpanCM()


def trace_genai_span(name, attributes=None, kind=None, **kwargs):
    """GenAI স্প্যান — strict ৮-attribute semconv allowlist (issue #1012 AC3)।

    # বাংলা মন্তব্য: GenAI semconv ভোকাবুলারি কেবল GenAI-মনোনীত স্প্যানে যায়;
    # এটি trace_span(policy="genai")-এর পূর্ণাঙ্গ এন্ট্রি-পয়েন্ট সংস্করণ।
    """
    return trace_span(name, attributes=attributes, kind=kind, policy="genai", **kwargs)
