pytest_plugins = "pytest_homeassistant"
import pytest
@pytest.fixture(autouse=True)
def enable_custom_integrations_fixture(enable_custom_integrations):
    yield

# This integration never accesses Bluetooth. The 2026.12.0 test harness
# mocks a removed symbol in the newer habluetooth dependency; skip only
# the unrelated Bluetooth fixture, not the HA lifecycle or entity tests.
@pytest.fixture(autouse=True)
def mock_bluetooth_adapters():
    yield
