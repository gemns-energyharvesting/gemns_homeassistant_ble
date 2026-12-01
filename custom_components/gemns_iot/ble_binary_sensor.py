"""BLE binary sensor platform for Gemns™ IoT integration."""

import logging
from typing import Any, Dict, Optional
from datetime import datetime, timezone

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorDeviceClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.restore_state import RestoreEntity

from .const import DOMAIN, CONF_ADDRESS, CONF_DEVICE_TYPE
from .ble_coordinator import GemnsBluetoothProcessorCoordinator

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Gemns™ IoT BLE binary sensors from a config entry."""
    _LOGGER.info("Setting up BLE binary sensor for entry %s", config_entry.entry_id)
    address = config_entry.unique_id
    if not address:
        _LOGGER.error("No address found in config entry")
        return

    # Get the BLE coordinator from runtime_data
    coordinator = config_entry.runtime_data
    if not coordinator:
        # Fallback: try to get from hass.data
        _LOGGER.warning("No coordinator in runtime_data, trying hass.data for entry %s", config_entry.entry_id)
        try:
            coordinator = hass.data[DOMAIN][config_entry.entry_id]["coordinator"]
        except KeyError:
            _LOGGER.error("No coordinator found in runtime_data or hass.data for entry %s", config_entry.entry_id)
            return
    
    _LOGGER.info("BLE coordinator found for entry %s, creating binary sensor entities", config_entry.entry_id)
    
    # Create binary sensor entities based on device type
    entities = []
    
    # Create a binary sensor entity for leak detection
    binary_sensor_entity = GemnsBLEBinarySensor(coordinator, config_entry)
    entities.append(binary_sensor_entity)
    
    if entities:
        async_add_entities(entities)


class GemnsBLEBinarySensor(BinarySensorEntity, RestoreEntity):
    """Representation of a Gemns™ IoT BLE binary sensor."""

    def __init__(
        self,
        coordinator: GemnsBluetoothProcessorCoordinator,
        config_entry: ConfigEntry,
    ) -> None:
        """Initialize the BLE binary sensor."""
        self.coordinator = coordinator
        self.config_entry = config_entry
        # Don't store address statically - get it dynamically from config data
        
        # Set up basic entity properties
        self._attr_name = self._sensor_name(coordinator.data.get("device_type"))
        self._attr_unique_id = f"{DOMAIN}_{config_entry.entry_id}_binary"
        self._attr_should_poll = False
        
        # Set device info - will be updated when device type is known
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, config_entry.entry_id)},
            name=self._attr_name,
            manufacturer="WePower Technologies, LLC.",
            model=f"Gemns™ {self._device_model(coordinator.data.get("device_type"))}",
        )
        
        # Initialize binary sensor properties
        self._attr_device_class = None
        self._attr_is_on = None
        self._attr_available = False
        
        self._device_type = self._configured_device_type() or "unknown"
        self._set_sensor_properties()
        
    @property
    def address(self) -> str:
        """Get the current MAC address from config data."""
        return self.config_entry.data.get(CONF_ADDRESS, self.config_entry.unique_id)
        
    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.coordinator.available and self._attr_available

    @property
    def extra_state_attributes(self) -> Dict[str, Any]:
        """Return entity specific state attributes."""
        attrs = {
            "address": self.address,
            "device_type": self._device_type,
            "rssi": None,
            "last_seen": None,
            "ble_status": "inactive",
        }
        
        # Add data from coordinator if available
        if self.coordinator.data:
            attrs.update({
                "rssi": self.coordinator.data.get("rssi"),
                "last_seen": self.coordinator.data.get("timestamp"),
                "ble_status": "active" if self.coordinator.available else "inactive",
                "last_update_success": getattr(self.coordinator, 'last_update_success', True),
            })
            
            # Add sensor-specific attributes
            if "sensor_data" in self.coordinator.data:
                sensor_data = self.coordinator.data["sensor_data"]
                if "leak_detected" in sensor_data:
                    attrs["leak_detected"] = sensor_data["leak_detected"]
                if "event_counter" in sensor_data:
                    attrs["event_counter"] = sensor_data["event_counter"]
                if "sensor_event" in sensor_data:
                    attrs["sensor_event"] = sensor_data["sensor_event"]
        
        return attrs

    async def async_added_to_hass(self) -> None:
        """Call when entity is added to hass."""
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None and last_state.state in (STATE_ON, STATE_OFF):
            self._attr_is_on = last_state.state == STATE_ON

        registry = dr.async_get(self.hass)
        device = registry.async_get_device(identifiers={(DOMAIN, self.config_entry.entry_id)})
        if device is not None and device.sw_version is not None:
            registry.async_update_device(device.id, sw_version=None)

        # Register with coordinator to receive updates
        self._unsub_coordinator = self.coordinator.async_add_listener(self._handle_coordinator_update)
        # Set up cleanup when entity is removed
        self.async_on_remove(self._unsub_coordinator)
        self._update_from_coordinator()

    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        try:
            # Store previous state to detect changes
            previous_state = self._attr_is_on
            
            self._update_from_coordinator()
            
            # Check if state changed and log for automation debugging
            if previous_state != self._attr_is_on:
                _LOGGER.info("BINARY SENSOR STATE CHANGED: %s | Previous: %s | New: %s", 
                           self.address, previous_state, self._attr_is_on)
            
            self.async_write_ha_state()
        except Exception as e:
            _LOGGER.error("Error handling coordinator update for %s: %s", self.address, e)

    def _update_from_coordinator(self) -> None:
        """Update binary sensor state from coordinator data."""
        self._attr_available = True
        if not self.coordinator.data:
            # Event-driven devices may have no data at startup. Leave the
            # initial state unknown and preserve any reading already received.
            return
            
        data = self.coordinator.data
        _LOGGER.info("UPDATING BINARY SENSOR: %s | Coordinator data: %s", self.address, data)
        
        self._device_type = data.get("device_type", "unknown")
        self._attr_name = self._sensor_name(self._device_type)

        _LOGGER.info("DEVICE TYPE: %s | Type: %s | Name: %s", self.address, self._device_type, self._attr_name)
        
        # Set sensor properties based on device type
        self._set_sensor_properties()
        
        # Update device info with proper name and model
        self._update_device_info()
        
        # Extract binary sensor value
        self._extract_binary_sensor_value(data)
        
        _LOGGER.info("BINARY SENSOR UPDATED: %s | Available: %s | Value: %s | BLE_active: %s | Coordinator_available: %s", 
                     self.address, self._attr_available, self._attr_is_on, True, self.coordinator.available)
        
    def _set_sensor_properties(self) -> None:
        """Set binary sensor properties based on device type (matching device_type_t enum)."""
        device_type = self._device_type.lower()
        
        # Set properties based on device type (matching device_type_t enum)
        if device_type == "leak_detector":
            # DEVICE_TYPE_LEAK_SENSOR = 4 - moisture device class
            self._attr_device_class = BinarySensorDeviceClass.MOISTURE
            self._attr_icon = "mdi:water"
            
        elif device_type == "vibration_sensor":
            # DEVICE_TYPE_VIBRATION_MONITOR = 2 - vibration device class
            self._attr_device_class = BinarySensorDeviceClass.VIBRATION
            self._attr_icon = "mdi:vibrate"
            
        elif device_type == "two_way_switch":
            # DEVICE_TYPE_TWO_WAY_SWITCH = 3 - opening device class (on/off)
            self._attr_device_class = BinarySensorDeviceClass.OPENING
            self._attr_icon = "mdi:toggle-switch"
            
        elif device_type in ["button", "legacy"]:
            # DEVICE_TYPE_BUTTON = 1, DEVICE_TYPE_LEGACY = 0 - problem device class
            self._attr_device_class = BinarySensorDeviceClass.PROBLEM
            if device_type == "button":
                self._attr_icon = "mdi:gesture-tap-button"
            else:  # legacy
                self._attr_icon = "mdi:chip"
            
        else:
            # Unknown device type - generic binary sensor
            self._attr_device_class = BinarySensorDeviceClass.PROBLEM
            self._attr_icon = "mdi:alert"

    def _configured_device_type(self) -> str:
        """Normalize the device type stored in the config entry."""
        configured_types = {
            "0": "legacy",
            "1": "button",
            "2": "vibration_sensor",
            "3": "two_way_switch",
            "4": "leak_detector",
        }
        configured_type = str(self.config_entry.data.get(CONF_DEVICE_TYPE, "")).lower()
        return configured_types.get(configured_type, configured_type)

    def _device_model(self, detected_type: str | None) -> str:
        """Use the configured device type for stable device registry metadata."""
        models = {
            "legacy": "Battery-free Legacy Device",
            "button": "Battery-free Button",
            "vibration_sensor": "Battery-free Vibration Monitor",
            "two_way_switch": "Battery-free Two-Way Switch",
            "leak_detector": "Battery-free Leak Detector",
        }
        device_type = self._configured_device_type()
        if device_type in models:
            return models[device_type]
        return models.get(detected_type, "Battery-free IoT Device")

    def _update_device_info(self) -> None:
        """Update device info with proper name and model."""
        device_type = self._device_type.lower()
        
        # Set suggested area based on device type
        area_map = {
            "leak_detector": "Kitchen",
            "vibration_sensor": "Garage", 
            "button": "Living Room",
            "two_way_switch": "Bedroom",
            "legacy": "Office"
        }
        suggested_area = area_map.get(device_type, "Home")
        
        # Update device info
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self.config_entry.entry_id)},
            name=self._attr_name,
            manufacturer="WePower Technologies, LLC.",
            model=f"Gemns™ {self._device_model(device_type)}",
            suggested_area=suggested_area,
        )
        

    def _sensor_name(self, detected_type: str | None) -> str:
        """Include the device type and a short Bluetooth identifier."""
        model = self._device_model(detected_type).removeprefix("Battery-free ")
        label = "Gemns™ IoT" if model == "IoT Device" else f"Gemns™ IoT {model}"
        address = (self.address or "").replace(":", "")
        if len(address) != 12 or address == "000000000000":
            return label

        try:
            number = int(address[-6:], 16) % 1000
        except ValueError:
            return label
        return f"{label} - {number:03d}"

    def _extract_binary_sensor_value(self, data: Dict[str, Any]) -> None:
        """Extract binary sensor value from coordinator data."""
        _LOGGER.info("EXTRACTING BINARY SENSOR VALUE: %s | Data: %s", self.address, data)
        
        # Try to get sensor value from sensor_data
        sensor_data = data.get("sensor_data", {})
        _LOGGER.info("SENSOR DATA: %s | Sensor data: %s", self.address, sensor_data)
        
        if "leak_detected" in sensor_data:
            # DEVICE_TYPE_LEAK_SENSOR = 4 - EVENT_TYPE_LEAK_DETECTED = 4
            self._attr_is_on = sensor_data["leak_detected"]
            _LOGGER.info("LEAK BINARY SENSOR: %s | Leak detected: %s | Value: %s", 
                        self.address, sensor_data["leak_detected"], self._attr_is_on)
            
        elif "vibration_detected" in sensor_data:
            # DEVICE_TYPE_VIBRATION_MONITOR = 2 - EVENT_TYPE_VIBRATION = 1
            self._attr_is_on = sensor_data["vibration_detected"]
            _LOGGER.info("VIBRATION BINARY SENSOR: %s | Vibration detected: %s | Value: %s", 
                        self.address, sensor_data["vibration_detected"], self._attr_is_on)
            
        elif "switch_on" in sensor_data:
            # DEVICE_TYPE_TWO_WAY_SWITCH = 3 - EVENT_TYPE_BUTTON_ON = 3
            self._attr_is_on = sensor_data["switch_on"]
            _LOGGER.info("SWITCH BINARY SENSOR: %s | Switch on: %s | Value: %s", 
                        self.address, sensor_data["switch_on"], self._attr_is_on)
            
        elif "button_pressed" in sensor_data:
            # DEVICE_TYPE_BUTTON = 1, DEVICE_TYPE_LEGACY = 0 - EVENT_TYPE_BUTTON_PRESS = 0
            self._attr_is_on = sensor_data["button_pressed"]
            _LOGGER.info("BUTTON BINARY SENSOR: %s | Button pressed: %s | Value: %s", 
                        self.address, sensor_data["button_pressed"], self._attr_is_on)
            
        elif "sensor_event" in sensor_data:
            # For other sensors, use sensor_event as binary state
            self._attr_is_on = sensor_data["sensor_event"] > 0
            _LOGGER.info("SENSOR EVENT BINARY: %s | Event: %s | Value: %s", 
                        self.address, sensor_data["sensor_event"], self._attr_is_on)
            
        else:
            # No specific binary value found, check if this is a leak detector
            if "leak" in self._device_type.lower():
                # For leak sensors without data, assume no leak (False)
                self._attr_is_on = False
                _LOGGER.info("LEAK DETECTOR DEFAULT: %s | No leak data, assuming no leak (False)", self.address)
            else:
                # For other sensors, default to False
                self._attr_is_on = False
                _LOGGER.warning("NO BINARY VALUE: %s | No leak detection or sensor event found", self.address)

    async def async_update(self) -> None:
        """Update binary sensor state."""
        await self.coordinator.async_request_refresh()
