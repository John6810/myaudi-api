# Home Assistant: warning lights from an existing sensor

Use the status report you already collect. The [command-line sensor](../ha_sensor.py)
reads the selected vehicle's status and position without trips. Parsing warning
lights adds no requests, but running the script again can contact Audi. Do not
add a second collector, shorten the polling interval or force a refresh.

## Existing command-line sensor

Set `AUDI_DEFAULT_VIN` privately to keep the selection stable if the fleet order
changes. Without it, the script selects the first vehicle. See the
[sensor contract](api-reference.md#ha-command_line-sensor) for selection errors.

Append these names to the existing sensor's `json_attributes` list:

```yaml
- warning_lights_available
- warning_lights_count
- warning_lights_captured_at
- warning_lights_items
```

The last two attributes are optional for a count-only display. The capture time
comes from the vehicle, not Home Assistant, and can be missing. Each item can
contain `text`, `category` and `priority`; an unnamed item still counts. Omit
the list if the recorder does not need to retain these messages.

Add a local template sensor under the existing `template:` configuration.
Replace the example entity ID with the actual source entity in both templates.

```yaml
template:
  - sensor:
      - name: "Audi warning lights"
        availability: >-
          {% set source = 'sensor.audi_connect' %}
          {% set count = state_attr(source, 'warning_lights_count') %}
          {{ has_value(source)
             and state_attr(source, 'warning_lights_available') is true
             and count is integer and count >= 0 }}
        state: >-
          {{ state_attr('sensor.audi_connect', 'warning_lights_count') }}
```

| Report | Available | Count | Items |
|---|---|---|---|
| One warning | true | 1 | One filtered object |
| Explicitly empty | true | 0 | Empty list |
| Missing or unreadable | false | null | null |

Never default a missing count to zero. A zero describes only that report, not
the vehicle's current safety. If the source state is range, an unknown range
also makes this template unavailable. A failed command may leave old attributes
in Home Assistant; check the capture time before interpreting a retained value.

## Existing REST sensor

The [REST contract](api-reference.md) uses a nested report instead of flat
attributes. From the existing `vehicles` array, require exactly one match for
the configured vehicle before reading its `warning_lights`. A failed vehicle
can be absent even when others succeeded. Require `report['available'] is true`
and a nonnegative integer `report['count']`; treat other results as unavailable.
Use `report['items']` rather than `report.items` in Jinja to avoid the dictionary
method. Read `report['captured_at']` for the vehicle timestamp.
