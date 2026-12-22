# SolidPing for Home Assistant

Your [SolidPing](https://www.solidping.io) checks as Home Assistant entities, updated the moment something goes down,
and an alert from SolidPing when Home Assistant itself goes offline. Works with the hosted service and with your own
server.

![A check in Home Assistant](docs/device.png)

## Install

1. Open this repository in the Marketplace of your Home Assistant, and select **Install**:

   [![Open this integration on your Home Assistant.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=solidping&repository=home-assistant&category=integration)

   Or by hand: **Settings > Marketplace > Add from link**, with `https://github.com/solidping/home-assistant`.
2. Restart Home Assistant if it asks for it.
3. Add the integration, and give the address of your server:

   [![Add the SolidPing integration to your Home Assistant.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=solidping)

   Or by hand: **Settings > Devices & services > Add integration > SolidPing**.
4. SolidPing opens in your browser: pick the organization and click **Approve**.

Home Assistant 2026.10 has no Marketplace. There, use [HACS](https://www.hacs.xyz/): menu (top right),
**Custom repositories**, the same address with the type **Integration**, then download **SolidPing** and restart.

Without either: copy `custom_components/solidping` into the `custom_components` folder of your configuration.

Needs Home Assistant 2026.10 or later. Add the integration once per organization.

## What you get

Each check is a device with:

| Entity | Content |
|---|---|
| Binary sensor | On while the check is up. Off only for a confirmed outage; unknown when paused or without data |
| Status | The exact SolidPing status: up, warning, degraded, validating, down, no data, pending, paused |
| Response time | Of the last probe, unknown when it failed |
| Uptime | Over 30 days. The 24-hour and 7-day sensors are there too, disabled by default |
| Monitoring | A switch: turn it off to pause the check, on to resume it |

The organization is a device too, with the number of **checks down**, the number of **open incidents**, and an
**incident** event entity that fires when an incident is `opened`, `acknowledged` or `resolved`.

Checks created or deleted in SolidPing appear and disappear by themselves.

### Heartbeat

With **Alert me when Home Assistant goes offline**, the integration creates a heartbeat check in SolidPing and pings it
every minute. After 5 minutes of silence SolidPing marks it down and alerts you like for any other check. This only
helps if SolidPing runs somewhere else than Home Assistant. Turning the option off, or removing the integration, pauses
that check.

### Actions

- `solidping.start_maintenance`: opens a maintenance window now, for a duration, on the checks you choose (or on the
  whole organization, by choosing its device). It returns a `maintenance_uid`.
- `solidping.end_maintenance`: ends it before its time.

## Examples

Turn a light red when the website goes down:

```yaml
triggers:
  - trigger: state
    entity_id: binary_sensor.website
    to: "off"
actions:
  - action: light.turn_on
    target:
      entity_id: light.office
    data:
      color_name: red
```

Notify on any new incident:

```yaml
triggers:
  - trigger: state
    entity_id: event.acme_incident
    not_from: unavailable
conditions:
  - condition: state
    entity_id: event.acme_incident
    attribute: event_type
    state: opened
actions:
  - action: notify.notify
    data:
      message: "{{ trigger.to_state.attributes.title }}: {{ trigger.to_state.attributes.reason }}"
```

Reboot the router without an alert:

```yaml
sequence:
  - action: solidping.start_maintenance
    data:
      device_id: "{{ device_id('binary_sensor.router') }}"
      duration: "00:10:00"
      title: Router reboot
    response_variable: maintenance
  - action: switch.turn_off
    target:
      entity_id: switch.router_plug
  - delay: "00:00:10"
  - action: switch.turn_on
    target:
      entity_id: switch.router_plug
  - wait_for_trigger:
      - trigger: state
        entity_id: binary_sensor.internet
        to: "on"
    timeout: "00:08:00"
  - action: solidping.end_maintenance
    data:
      maintenance_uid: "{{ maintenance.maintenance_uid }}"
```

## How it updates

The integration keeps a websocket open to SolidPing, from Home Assistant outwards, so nothing has to be exposed to the
internet. A status change or an incident is read at once, response times at most every 30 seconds. If the websocket is
not available, it polls every minute.

## Permissions

The approval creates an API token named **Home Assistant** in your SolidPing account. It is valid 90 days, or for the
duration you choose when approving (since SolidPing 0.74). When it expires, Home Assistant asks you to approve again.
You can also create a token yourself (**Account > Tokens**) in the organization you want, and enter it in the form.

A token acts as its owner. A viewer's token is enough for the sensors. The switches, the maintenance actions and the
creation of the heartbeat check need the user role.

## Problems

Download the diagnostics of the integration (they hold no token, name or address) and open an
[issue](https://github.com/solidping/home-assistant/issues).
