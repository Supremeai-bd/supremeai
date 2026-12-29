"""p95 gauge (২০২৬-১২-২৯ audit Cat12 P2)।

/metrics-এ Histogram ছিল কিন্তু সরাসরি p95 gauge ছিল না — এখন
journal-ভিত্তিক সঠিক p95 ``gateway_http_request_duration_p95_seconds``
হিসেবে expose হয় (prometheus_client পথেও)।
"""

from gateway.metrics_exporter import (
    _MAX_JOURNAL_SAMPLES,
    _fallback_p95,
    record_request,
    render_metrics,
    reset_for_tests,
)


def _clear():
    reset_for_tests()


def test_p95_gauge_rendered_in_fallback():
    _clear()
    for i in range(100):
        record_request("GET", "/v1/chat", 200, 0.01 * (i + 1))  # 0.01..1.00
    body, _ct = render_metrics()
    assert "gateway_http_request_duration_p95_seconds" in body
    # p95 of 0.01..1.00 (index int(0.95*100)=95) = 0.96
    assert 'p95_seconds{method="GET",path="/v1/chat"} 0.960000' in body


def test_fallback_p95_quantile_math():
    _clear()
    assert _fallback_p95("GET", "/x") is None
    for v in [0.1, 0.2, 0.3, 0.4]:
        record_request("GET", "/x", 200, v)
    # index min(3, int(0.95*4)=3) → 0.4
    assert _fallback_p95("GET", "/x") == 0.4


def test_journal_bounded():
    _clear()
    for _ in range(_MAX_JOURNAL_SAMPLES + 5):
        record_request("GET", "/y", 200, 0.01)
    from gateway.metrics_exporter import _FALLBACK_LATENCY_JOURNAL

    assert len(_FALLBACK_LATENCY_JOURNAL[("GET", "/y")]) == _MAX_JOURNAL_SAMPLES
