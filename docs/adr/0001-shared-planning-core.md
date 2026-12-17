# One shared Python planning core

The website and QGIS plugin will use one pure Python planning implementation
to prevent route and calculation differences. The Django application imports
the package in-process. The QGIS plugin bundles the same released Python source
so planning and KMZ export work offline.

A separate calculation service, Rust binaries, browser Python, and permanent
independent Python/JavaScript engines are rejected. The browser sends planning
inputs to the existing Django application and renders its returned result.

The package must not depend on QGIS, Django, browser state, or persistence. The engine owns KMZ
serialization. It has a versioned JSON-compatible contract and versioned drone
profiles. The core has its own repository and releases; Django installs a
release and the QGIS ZIP vendors that exact release as source.

Migration is phased. The first phase covers 2D planning without terrain:
direction, route generation, splitting, photo actions, and statistics. Existing
website and plugin engines remain only while a feature has not migrated. Saved
routes remain unchanged until explicit regeneration.

Implementation status: releases through `v0.3.0` share 2D geometry, automatic
direction, route ordering, WGS84 measurements, route-level statistics, split
helpers, and drone profiles. Complete split policy, recovery/per-flight totals,
photo actions, and the full versioned `plan_2d` result remain to be migrated.

The shared core owns coordinate normalization, route geometry and ordering,
flight splits, photo actions, stopping times, measurements, and estimates.
Website and plugin adapters own UI, map drawing, persistence, sync, and file delivery. The engine owns XML
serialization. Exporters serialize core decisions without recalculating them.

The QGIS package must install without a terminal, compiler, or dependency
installer on Windows x64, Linux x64, macOS Intel, and macOS Apple Silicon.
Pure Python source avoids the official repository's native-binary exception,
but installation and operation still require tests on the supported QGIS and
Python versions.

The website requires a network request to Django for new calculations. The
plugin remains fully offline after installation. Requests are debounced in the
browser so editing does not create a request for every intermediate value.

Calculation rules use WGS84 ellipsoidal measurements, explicit recovery travel,
capture-based photo counts, and named time allowances. Sync rejects unsupported
engine or contract versions and asks the user to update. Updating software never
regenerates a saved route.

## Contract 2 integration

The plugin pins the engine 2.0.0 candidate by immutable commit. Newly generated
2D, Orbit and Oblique missions use contract 2 and its engine-owned numeric
precision. Saved results still compare exactly; consumers never round imported
results to make them match. Contract-1 missions retain their original replay
behavior and saved routes until explicit regeneration. Both consumers must be
updated before transferring contract-2 missions. The corridor coverage band is
a UI overlay and does not affect the engine route.

Corridor planning uses the shared engine from version 2.3.0. Its contract takes
one open centre line, the full mapped width, optional interior-vertex mission
breaks, and optional terrain samples. The plugin retains saved legacy Corridor
routes without regenerating them. New regeneration of a multipart line is
rejected with an instruction to plan its disconnected parts as separate
missions; no parts are silently joined or dropped. Imported engine routes keep
their saved flight boundaries and terrain elevations until explicit
regeneration.
