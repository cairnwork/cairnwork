"""Shared pytest setup for tests/property.

Hypothesis settings are NOT registered or loaded here: a global load_profile would change every
other Hypothesis test in the suite. Each test file applies its own PROP_SETTINGS instead
(PROP_MAX_EXAMPLES=500 for a deep run).
"""
