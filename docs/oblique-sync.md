# Oblique mission sync

Oblique missions use the version 1 mission-sync envelope. Their saved planning
request and result retain their own engine contract version. Engine 1.4.0 added
`plan_oblique`; earlier servers and plugins reject unsupported missions without
changing saved routes.

The mission uses `settings.mapping_style: "oblique"` and a polygon survey area.
Consumer and enterprise Waypoint missions use the ordinary grid, capture,
reverse-route and flight-splitting settings. Three additional settings are
required for these modes:

| Setting | Values |
| --- | --- |
| `oblique_pattern` | `fast` or `full`; new missions default to `fast` |
| `oblique_pitch` | Camera pitch in degrees, -85 to -20; default -45 |
| `oblique_nadir` | Boolean; default true |

These map to the engine request's `pattern`, `gimbal_pitch_deg`, and
`include_nadir`. Both consumers preserve the saved request and result, including
each pass's flight boundaries, camera heading and pitch. Regeneration is explicit.

Enterprise System mode syncs Smart Oblique as `enterprise_mode: "system"` with
`oblique_pitch` from -80 to -45 degrees, `altitude_mode` (`alt` or `agl`),
`shoot_type: "time"`, and semi-automatic capture. Its saved engine operation is
`plan_enterprise_oblique`. Pilot 2 chooses the camera views, so this mode does
not send `oblique_pattern`, `oblique_nadir` or `oblique_combine_passes`. It does
not split the route. Enterprise Waypoint mode uses `enterprise_mode: "waypoint"`
and full capture with the ordinary `plan_oblique` settings above. Multi-sensor
enterprise aircraft also send the selected `sensor_code`.

Website sync rejects Oblique Terrain Follow. System AGL is carried through
`altitude_mode: "agl"`, with a zero launch offset; it is distinct from the
Oblique Terrain Follow control. Cross-hatch is unsupported. Terrain-following
plugin missions must be exported locally, or Terrain Follow must be disabled
and the route regenerated before sync. A flat engine result must never be
presented as the terrain-adjusted route.

For consumer and Waypoint missions, each flight belongs to one pass by default.
With `oblique_combine_passes` enabled, a flight can contain multiple passes.
Nadir and Fast passes follow the flight line. Full passes hold their
engine-supplied heading. Every flight exports separately,
with its own camera actions. Shared-engine validation and the mission settings
must agree before a saved route can be exported.

Engine 1.4.1 corrects narrow-area grids and Fast pass geometry. Saved 1.4.0 Fast
routes are verified using their original geometry and remain visible unchanged,
but require explicit regeneration before export or sync from the plugin.
