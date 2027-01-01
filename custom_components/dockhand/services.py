"""Global Dockhand actions."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import ServiceCall, ServiceResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .api import DockhandApiError
from .const import DOMAIN
from .coordinator import DockhandDataUpdateCoordinator


def _text(value: object) -> str:
    """Only copy string fields into automation traces."""
    return value.strip() if isinstance(value, str) else ""


def _update_details(
    item: dict[str, Any], environment: str, containers: dict[str, dict[str, Any]]
) -> dict[str, str]:
    """Resolve ID-only results within this connection and environment."""
    runtime_id = _text(item.get("containerId")).lower()
    container = containers.get(runtime_id, {})
    if runtime_id and not container:
        matches = [
            record
            for key, record in containers.items()
            if key.startswith(runtime_id) or runtime_id.startswith(key)
        ]
        if len(matches) == 1:
            container = matches[0]
    name = _text(item.get("containerName")) or _text(container.get("name"))
    image = (
        _text(item.get("currentImage"))
        or _text(container.get("image"))
        or _text(item.get("imageName"))
        or _text(item.get("image"))
    )
    return {
        "container": name.lstrip("/") or runtime_id,
        "environment": environment,
        "image": image,
    }


async def async_check_image_updates(call: ServiceCall) -> ServiceResponse:
    """Scan all configured environments, refreshing each connection once."""
    failures: list[str] = []
    updates: list[dict[str, str]] = []
    checked = total = updates_found = 0
    for entry in call.hass.config_entries.async_entries(DOMAIN):
        if entry.state is not ConfigEntryState.LOADED:
            continue
        coordinator: DockhandDataUpdateCoordinator = entry.runtime_data
        snapshot = coordinator.data
        environments = snapshot["environments"]
        if not environments:
            continue
        for env_id, env in environments.items():
            environment = _text(env.get("name")) or str(env_id)
            source = f"{entry.title} / {environment}"
            try:
                result = await coordinator.client.check_container_updates(env_id)
            except DockhandApiError as err:
                failures.append(f"{source} ({err})")
                continue
            checked += 1
            if not call.return_response:
                continue
            total += result["total"]
            updates_found += result["updatesFound"]
            containers = {
                str(record["id"]).lower(): record
                for record in snapshot["containers"].values()
                if record["environment_id"] == env_id
            }
            for item in result["results"]:
                if item.get("error"):
                    # Registry error bodies may contain credentials or internal URLs.
                    details = _update_details(item, environment, containers)
                    target = details["image"] or details["container"] or "unknown"
                    failures.append(f"{source} (image check failed: {target})")
                elif item.get("hasUpdate") is True:
                    updates.append(_update_details(item, environment, containers))
        await coordinator.async_request_refresh()

    if not checked and not failures:
        if not call.return_response:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="no_environments"
            )
        failures.append("No Dockhand environments are loaded.")
    if call.return_response:
        return {
            "total": total,
            "updates_found": updates_found,
            "environments_checked": checked,
            "errors": [*failures],
            "updates": [{**update} for update in updates],
        }
    if failures:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="global_image_check_failed",
            translation_placeholders={"failures": ", ".join(failures)},
        )
    return None
