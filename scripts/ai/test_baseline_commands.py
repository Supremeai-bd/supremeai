from baseline_commands import validate_registry


def test_baseline_registry_is_valid():
    assert validate_registry() == []  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
