"""M5 fixtures: reuse the M4 offline coordinator, fake live provider and network guard."""

from tests.m4.conftest import (  # noqa: F401 - re-exported pytest fixtures
    coordinator,
    live_coordinator,
    no_external_network,
)
