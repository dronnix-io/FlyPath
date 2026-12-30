<div align="center">
  <img src="icon.png" width="96" alt="FlyPath icon"/>
</div>

# FlyPath

**FlyPath** is a free, open-source QGIS plugin for planning drone mapping and 3D capture missions and sending them straight to DJI Fly, or to DJI Pilot 2 for enterprise drones. It writes DJI's own WPML mission files (KMZ), so no conversion tools or third-party flight apps are needed.

Draw or pick a survey area in QGIS, choose a mission type, preview the route on the map, and save it to your computer or send it to the DJI RC (or the DJI RC Plus) over USB.

Developed and maintained by [Dronnix](https://www.dronnix.com), a drone mapping and geospatial AI company.

Follow FlyPath updates on [X (@SalarDrones)](https://x.com/SalarDrones) and [LinkedIn](https://www.linkedin.com/in/salar-ghaffarian).

![The FlyPath panel in QGIS with a 2D mapping mission over a stadium](docs/images/panel_overview.png)

---

## Contents

- [What FlyPath does](#what-flypath-does)
- [Quick start](#quick-start)
- [Mission types](#mission-types)
- [Choosing how the drone flies](#choosing-how-the-drone-flies)
- [Terrain, takeoff and splitting](#terrain-takeoff-and-splitting)
- [Enterprise drones (DJI Pilot 2)](#enterprise-drones-dji-pilot-2)
- [Step-by-step guide](#step-by-step-guide)
- [Your missions on flypath.io](#your-missions-on-flypathio)
- [Supported drones](#supported-drones)
- [Requirements](#requirements)
- [Installation](#installation)
- [Known limitations](#known-limitations)
- [Contributing](#contributing)

---

## What FlyPath does

- **Five mission types:** 2D Mapping, Oblique Mapping, Corridor Mapping, Orbit (3D Model) and Panorama.
- **Consumer and enterprise drones:** DJI Fly drones such as the Mini 4 Pro, and with DJI Pilot 2 the DJI Matrice 4 series, the Matrice 3D and 3TD, the Matrice 30 and 30T, and the Mavic 3 Enterprise series.
- **Plans with your GIS data:** draw an area, or use any polygon or line layer or a QGIS selection.
- **Shows the real route:** a live preview with flight time, distance, photos, waypoints and batteries.
- **Handles big jobs:** splits a survey into several flights by battery and waypoint limit.
- **Follows the ground:** optional terrain follow from free online elevation data or your own DEM.
- **Sends to the controller:** replaces a mission on the DJI RC over USB, with a picture of each mission so you pick the right one.
- **Works with flypath.io:** save missions to your flypath.io account and open them again in QGIS.

---

## Quick start

1. Install FlyPath from **Plugins > Manage and Install Plugins** (search for FlyPath).
2. Open it from **Plugins > FlyPath > FlyPath**. The panel opens on the right.
3. Choose a **Mission Type** and your **Drone**.
4. Under **Survey Area**, click **Draw** and draw your area on the map, or pick a layer.
5. Set the **Altitude** (or **GSD**) and the overlap, then click **Preview on Map**.
6. Under **Export Mission**, choose **Send to DJI RC** or **Save to computer** and export.

New to FlyPath? Watch the walkthrough:

[![Watch the FlyPath tutorial on YouTube](https://img.youtube.com/vi/uhaE7L8n0Fc/hqdefault.jpg)](https://www.youtube.com/watch?v=uhaE7L8n0Fc)

> The video was recorded on an earlier release, so the panel looks different and newer features are not shown, but the workflow is the same.

---

## Mission types

Pick the type under **Mission Setup > Mission Type**. The panel changes to show only the settings that type uses.

### 2D Mapping

A grid of flight lines over a survey area, with the camera straight down. Use it for orthomosaics, maps and elevation models.

![2D Mapping: straight flight lines over the survey area, with numbered waypoints](docs/images/mission_2d.png)

- Lines stay inside irregular areas (L, U or notched shapes) instead of crossing the gaps.
- **Direction** sets the angle of the lines; **Auto** picks the angle that gives the shortest flight.
- **Margin** extends the area outward, to cover the edges.

### Oblique Mapping

The area photographed from four sides with a tilted camera, for 3D models of buildings, sites and terrain. Set the tilt with **Camera Angle** (default -45°). An optional **Nadir Pass** flies the area straight down first.

Choose one of two **Patterns**:

**Fast** (default): two crossing grids with the drone facing along each line, so neighbouring lines photograph opposite sides. About half the flight time of Full, and the drone always flies forwards.

![Oblique Mapping, Fast pattern: two crossing grids that reach past the area](docs/images/mission_oblique_fast.png)

**Full:** four passes, one facing each side, like DJI Pilot 2's oblique routes. The drone holds its heading for the whole pass, so it flies some lines sideways or backwards. It gives the most complete 3D coverage.

![Oblique Mapping, Full pattern: four passes, each moved out to one side of the area](docs/images/mission_oblique_full.png)

*Both pictures show the passes without the Nadir Pass.*

- Each pass reaches past the area by altitude / tan(camera angle), so the middle of every photo still lands inside the area and its edges are seen from every side.
- Line and photo spacing follow the tilted camera's distance to the ground, so the overlap you set is kept.
- By default every pass flies as its own flights. The RC part picker names each one, for example **Nadir**, **Grid** or **Facing NE**.
- Tick **Combine passes** under Mission Splitting to fly the passes together instead: a flight then carries whole passes until a battery or **Max Waypoints** runs out, and the camera turns at the start of each pass.

### Corridor Mapping

Parallel passes along a centre line, for roads, pipelines, rivers and power lines. Draw or pick a line instead of a polygon, and set the **Buffer** (how far to map on each side).

![Corridor Mapping: parallel passes along a centre line](docs/images/corridor_overview.png)

- FlyPath adds as many passes as the buffer needs, following the line's curves and corners.
- **Min Flights** splits the corridor into that many stretches, and **Set Mission Breaks** lets you click line vertices to force a break, for example at a safe landing spot.

### Orbit (3D Model)

Circles around an object with the camera facing it, for 3D models of buildings, towers and statues. Click the centre on the map, or press and drag to set the radius too.

![Orbit (3D Model): three rings at different sizes around a stadium](docs/images/mission_orbit_rings.png)

- **+ Add Ring** adds up to 3 rings around the same centre, each with its own **Radius**, **Altitude** and **Camera Tilt**. They are flown in order.
- **Edit** moves or resizes the circle with handles; **Remove** clears it.
- **Reverse route** flies the rings counterclockwise.
- Rings that need more than one battery are split into flights, whole rings first.

### Panorama

Photos all around a point, for stitched 360° panoramas. DJI Fly missions cannot turn the drone in place, so at each point the drone flies small laps (3 to 5 m) facing outward and takes a photo at each heading: one lap per camera row (0°, -30° and -60° with the default overlap), then one photo straight down. With a DJI Mini 4 Pro and 30% overlap that is 24 photos per point.

![Panorama: one point up close, with three small laps of waypoints facing outward (8, 8 and 7 photos) and the straight-down photo in the middle](docs/images/mission_panorama_laps.png)

Choose how the points are placed under **Survey Area > Panorama**:

- **Points:** click **Place Points on Map** and click each point, in the order to fly them. One point is a single panorama. Drag a point to move it; **Undo** removes the last one and **Remove** clears them all.
- **Area:** draw or pick a survey area, and FlyPath spreads the points over it on a hexagon grid, flown row by row. **Point Spacing** sets how far apart they are; **Auto** uses the altitude.

![Panorama in Points mode: seven numbered points around a car park, flown in the order they were placed](docs/images/mission_panorama_points.png)

![Panorama in Area mode: points spread on a hexagon grid inside the drawn area around a stadium](docs/images/mission_panorama_area.png)

- **Photo Overlap** sets the overlap between photos, around each row and between rows. **Nadir Photo** adds the straight-down photo.
- Points closer than 15 m are refused, because their laps would overlap.
- A mission that needs more than one flight is split between points, never in the middle of a panorama. The RC part picker names the points in each part.
- Stitch the photos of each point with panorama software such as PTGui or Hugin.

---

## Choosing how the drone flies

### Capture: Semi or Full

Set under **Mission Setup > Capture**. It works with every mission type except Panorama, which always takes a photo at every waypoint.

- **Semi:** FlyPath places waypoints only where the drone turns. Before takeoff, set the camera to interval capture (its shortest interval is shown next to **Front Overlap**). Fewer waypoints and a shorter flight.
- **Full:** FlyPath places a waypoint at every photo and the drone takes each photo by itself. Exact overlap with no camera setup, and the route stays on the lines in DJI Fly.

![Semi vs Full: in QGIS, Semi has waypoints at the turns and Full has one per photo; in DJI Fly, Semi with a curved path bends into loops while Full stays on the lines](docs/images/capture_semi_vs_full.png)

### Flight Path: Curved or Straight

Set under **Mission Setup > Flight Path**. The QGIS preview looks the same either way; the difference shows in DJI Fly.

- **Curved** (recommended): DJI Fly's own path. It survives saving or cloud-syncing the mission on the controller. With far-apart waypoints (Semi), the path bends between them; with Full capture it stays on the lines.
- **Straight:** exact straight lines with a stop at each waypoint. If you save the mission again on the controller, DJI Fly can reconnect the waypoints out of order, so use it only when you will not re-save it there.

![Curved vs Straight in DJI Fly: the same 14-waypoint mission drawn with curved loops and with straight lines](docs/images/flight_path_curved_vs_straight.png)

### Cross-hatch

Set under **Adv. Mission Organizers > Route Options** (2D Mapping only). It flies the grid a second time at 90°, which helps 3D models and LiDAR point clouds. It roughly doubles the flight time, photos and battery use.

![Cross-hatch off vs on: one set of lines, and the same grid flown again at 90 degrees](docs/images/cross_hatch_off_vs_on.png)

### Reverse route

Starts the mission from the other end. In 2D and Corridor Mapping the whole route is flown backwards, starting where it used to end; in Oblique Mapping each pass starts from its other end; in Orbit the rings are flown counterclockwise. It works with terrain follow, which then measures heights from the new start.

---

## Terrain, takeoff and splitting

### Terrain follow

Tick **Terrain follow** under Route Options. Each waypoint's height changes so the drone stays at the same height above the ground, using free online elevation data, or a DEM you select under Survey Area.

- **Full:** a height is set at every photo.
- **Semi:** a waypoint is added along a line only where the ground has risen or fallen by more than the **Terrain Tolerance**.
- **Oblique:** the height follows the higher of the ground below the drone and the ground the tilted camera looks at, so the drone never gets low over rising ground.
- **Orbit:** every waypoint holds its ring's altitude above the ground below it, so a ring on a slope follows the ground around the object.
- **Panorama:** all the photos of a point are taken at one height, the altitude above the ground at that point.

With terrain follow on, Orbit and Panorama also show the **DEM** and the **Takeoff Zone**, since heights are measured from the ground at the first waypoint.

![Terrain follow: extra waypoints added along the lines where the ground changes](docs/images/terrain_follow.png)

It follows bare ground, not trees or buildings, so keep a safe height. Elevation data is only kept in memory while you plan.

### Takeoff Zone and contours

DJI consumer missions fly at heights measured from the takeoff point. If you take off lower or higher than the first waypoint, the whole mission flies higher or lower than planned, and the GSD changes from one flight to the next.

Click **Show Takeoff Zone** to shade the ground near the first waypoint that is at the same height, within the **Tolerance** you set (shown as **GSD Variance**). Take off inside the zone and every repeat flight matches. **Show Contours** draws elevation contours over the area or the takeoff circles.

![Takeoff Zone: the ground each flight can take off from, shaded in purple](docs/images/takeoff_zone.png)

If you take off from something above the ground, such as a car roof, enter its height in **Launch Offset** and FlyPath corrects every waypoint height.

### Splitting into flights

Tick **Enable splitting** under Mission Splitting. FlyPath divides the mission into flights that each fit one battery and the **Max Waypoints** limit. **Split Missions** sets the smallest number of flights you want.

![A mission split into seven flights, each in its own colour, with its own start and end](docs/images/splitting_flights.png)

- Each flight is drawn in its own colour, with its own start and end markers, and listed in the Layers panel.
- **Save to computer** writes one KMZ per flight. **Send to DJI RC** sends one flight at a time, picked in **Mission part**.
- Flights of one pass or one ring share their joining waypoint, so each flight starts where the last one ended.

---

## Enterprise drones (DJI Pilot 2)

FlyPath plans missions for enterprise drones flown with **DJI Pilot 2**: the **DJI Matrice 4E**, **4T**, **4D** and **4TD**, **Matrice 3D** and **3TD**, **Matrice 30** and **30T**, and **Mavic 3E**, **3T** and **3M** (Mavic 3 Multispectral). Their missions were checked in DJI Pilot 2 on a **DJI RC Plus 2**.

### Choose the platform and mode

Under Mission Setup, set **Platform** to **Enterprise** and pick the drone. Next to it, **Mode** chooses how Pilot 2 flies the mission:

![The FlyPath panel with Platform set to Enterprise, the Matrice 4E selected and Mode set to System](docs/images/enterprise_platform_mode.png)

On the thermal drones (**Matrice 4T**, **4TD**, **3TD**, **30T** and **Mavic 3T**), **Sensor** chooses the camera: **Wide**, **IR** (thermal) or **Wide + IR**. It sets the GSD, the line spacing, the top speed and the photos Pilot 2 saves. Wide plans with the 12 MP photos Pilot 2 maps with (GSD 3.56 cm/px at 100 m on the Matrice 4T, 4TD and 30T, 3.52 cm/px on the Mavic 3T and Matrice 3TD). Wide + IR plans by the thermal camera, which sees less, so both keep their overlap. On the **Mavic 3M**, Sensor chooses **RGB** or **RGB + Multispectral**, which plans by the 5 MP band cameras (GSD 4.62 cm/px at 100 m, up to 5.8 m/s). Waypoint mode offers Wide + IR too, except on the Mavic 3T, and RGB + Multispectral is a System mode option only (see [Waypoint mode](#waypoint-mode)). System routes were checked against the routes Pilot 2 lays out itself on the RC Plus 2, and their lines match. The **Matrice 4D** and **4TD** are the DJI Dock 3 aircraft and the **Matrice 3D** and **3TD** the DJI Dock 2 aircraft. The Matrice 4D, Matrice 3D, Mavic 3E and Mavic 3M RGB plan like the Matrice 4E (GSD 2.69 cm/px at 100 m).

| Mode | What Pilot 2 does | Mission types |
|---|---|---|
| **System** | Lays out the flight lines itself from a DJI mapping route, like a mission made in Pilot 2 | 2D Mapping (area route), Oblique Mapping (Smart Oblique), Corridor Mapping (linear route) |
| **Waypoint** | Flies FlyPath's waypoints and takes a photo at each one | Every mission type |

### System mode

FlyPath plans the route with Pilot 2's own rules, so the preview, flight time, distance, photos and lines match what Pilot 2 shows after import.

- **Smart Oblique** flies one grid with the camera turning between five views, as Pilot 2 does. **Corridor Mapping** flies passes on both sides of the centre line, the Buffer wide on each side.
- **Photo Mode** sets how Pilot 2 triggers the camera: **Timed interval** or **Distance interval**. Pilot 2 sets the spacing from the front overlap.
- **Altitude Mode**: **ALT** keeps the altitude above the takeoff point (a flat route). **AGL** is terrain follow: FlyPath adds points along every leg where the ground moves more than the Terrain Tolerance, sets each one the altitude above the ground, and packs the terrain (DSM) in the mission, so Pilot 2 needs no download. Ground heights come from your DEM or the online elevation data and are written as WGS84 heights, as Pilot 2 expects.
- **Reverse route** flies the same lines from the other end.
- **Batteries** includes each battery's climb, the trip to the route and the trip home. Pilot 2 resumes the route after a battery swap. If one battery cannot reach part of the route from the planned takeoff point (a long corridor, for example), Batteries shows the minimum as **N+ (move takeoff)**: take off closer to where the route resumes for the later batteries.
- One System route is one mission, so splitting and Max Waypoints do not apply.

FlyPath refuses a System route it cannot make safe, with a message that says what to change:

- A survey area with holes or several parts: Pilot 2 area routes cannot leave anything out. Split the area, or use Waypoint mode.
- A corridor bend too sharp for the corridor width, where the passes would fold back.
- AGL terrain with gaps under the route.

### Waypoint mode

Every mission type, including Orbit and Panorama, written the way Pilot 2 saves its own waypoint missions, so Pilot 2 imports it unchanged. **Max Waypoints** defaults to 2,000 per flight. With splitting enabled, the planner adds flights as needed for the waypoint limit and battery allowance.

The flight time follows how Pilot 2 times each drone. The Matrice 30 and 30T, and the Matrice 4D and 4TD, speed up and brake more slowly and take longer at each photo point; FlyPath counts this, and their Waypoint missions came within about 1 % of Pilot 2's time on the RC Plus 2.

In Waypoint mode the **Matrice 4T**, **4TD**, **3TD** and **30T** offer **Wide**, **IR** and **Wide + IR**, as Pilot 2 does: on the RC Plus 2 it saves their Waypoint routes with both cameras selected. The **Mavic 3T** captures with one camera there, since Pilot 2 offers Wide or IR only, so a Wide + IR choice switches to IR (the same thermal spacing) and comes back in System mode. The Mavic 3M flies **RGB**. A Waypoint mission saved on flypath.io with a sensor its drone cannot fly in Waypoint mode opens with the single camera, says what changed (for example Wide + IR -> IR), and must be generated again before you save or export it.

> **Help us test Wide + IR in Waypoint mode.** We do not have these drones, so we could not test this in flight ourselves. If you fly a Matrice thermal drone, plan a short Waypoint mission with **Wide + IR** and fly it. On a Mavic 3T, plan it with **IR** and set Pilot 2's photo storage in the camera view to save both the visible and the thermal photo. Then check the SD card for both photos at each point and [open an issue](https://github.com/dronnix-io/FlyPath/issues) with the drone, its firmware and Pilot 2 versions, and what you found, so we can correct FlyPath.

### Send to DJI RC Plus

Under **Export Mission**, set **Destination** to **Send to DJI RC Plus (Pilot 2)**:

1. Connect the RC Plus to your computer with USB and allow file transfer.
2. Click **Send to DJI RC Plus**. FlyPath copies the mission (or each part of a split one) to the controller's Download folder. A mission with the same name there is never overwritten.
3. In DJI Pilot 2, open the flight route library, choose import, and pick the mission from Download.

![An orbit mission planned in QGIS with FlyPath beside the same mission imported in DJI Pilot 2: 81 waypoints and 81 photos in both, flight times 7 seconds apart](docs/images/enterprise_qgis_and_pilot2.png)

**Save to computer** works too: copy the KMZ to the controller yourself and import it in Pilot 2.

FlyPath looks for a DJI RC Plus or a DJI RC Pro Enterprise (the controller of the Mavic 3 Enterprise series and the Matrice 3D and 3TD). Only the DJI RC Plus 2 has been tested; if FlyPath does not find your controller, use Save to computer.

---

## Step-by-step guide

### Step 1: Define the survey area

Under **Survey Area**, choose the **Source** (**Draw** is selected when FlyPath opens):

- **Draw:** click **Draw Polygon on Map**, left-click to add points, right-click to finish. Backspace removes the last point and Escape cancels. **Edit** and **Remove** change or clear it.
- **Layer:** pick a polygon layer and feature already in your QGIS project.
- **Selection:** select a feature on the map with the QGIS selection tools, then click **Use QGIS Selection**.

Only one area is active at a time. Corridor Mapping uses a **line** instead of a polygon, in the same three ways, and shows its **Length** instead of its area. Orbit uses a **circle**: click **Draw Circle on Map** on the object, or press and drag to set the radius. Panorama uses **points** you click, or an area in **Area** mode.

**DEM** (optional) picks a loaded elevation raster for terrain follow, the takeoff zone and contours. Leave it on "none" to use the online data.

### Step 2: Set up the flight

#### Mission Setup

| Setting | What it does |
|---|---|
| Mission Type | **2D Mapping**, **Oblique Mapping**, **Corridor Mapping**, **Orbit (3D Model)** or **Panorama**. See [Mission types](#mission-types) |
| Capture | **Semi** or **Full**. See [Capture](#capture-semi-or-full). Panorama always takes a photo at every waypoint |
| Flight Path | **Curved** (recommended) or **Straight**. See [Flight Path](#flight-path-curved-or-straight) |
| Drone | Your drone model. It sets the camera used for GSD and photo spacing |

#### Flight Parameters

| Setting | What it does |
|---|---|
| Altitude | Height above the takeoff point, in metres. In an orbit with several rings, the selected ring's altitude. The minimum is 30 m for mapping and 10 m for Orbit and Panorama |
| Advanced: allow low altitude | For experienced pilots. Lowers the minimum to 5 m, for example for plant counting on trial plots. See [Low-altitude flight](#low-altitude-flight) |
| GSD | Ground detail per pixel, in cm. Linked to altitude: change one and the other follows |
| Side Overlap | How much neighbouring lines overlap. Higher means more lines |
| Front Overlap | **Full:** how much photos overlap along a line. **Semi:** the overlap you will get from the speed and the camera interval, shown with the shortest interval |
| Speed | Flight speed in m/s, within your drone's range |
| Direction | 2D and Oblique. The angle of the lines; **Auto** picks the shortest route |
| Margin | 2D and Oblique. Extends the survey area outward, in metres |
| Buffer | Corridor only. How far to map on each side of the centre line |
| Pattern | Oblique only. **Fast** or **Full** |
| Camera Angle | Oblique only. Camera tilt of the oblique passes, -85° to -20°; -45° to -60° suits 3D models |
| Nadir Pass | Oblique only. Fly the area straight down before the oblique passes (on by default) |
| Radius | Orbit only. Size of the selected ring, in metres |
| Camera Tilt | Orbit only. Camera tilt of the selected ring: 0° is the horizon, -90° straight down |
| Photo Overlap | Panorama only. Overlap between photos, around each row and between rows (default 30%) |
| Nadir Photo | Panorama only. End each panorama with a photo straight down (on by default) |
| Point Spacing | Panorama Area mode only. Distance between points; **Auto** uses the altitude |

2D and Corridor missions always look straight down (-90°).

##### Low-altitude flight

**Advanced: allow low altitude** under Altitude lowers the minimum to 5 m, for experienced pilots. The first time you tick it, FlyPath asks you to accept that you are responsible for flying this low: checking the site for trees, buildings, poles, power lines, people and crops, and following local minimum-height rules. Obstacle avoidance is not a guarantee.

- While the altitude is below the usual minimum, a red warning shows under Altitude, and FlyPath asks again before each export.
- In Semi, watch the **Front Overlap** read-out: this low, the drone usually has to fly slower to keep the overlap.
- Do not rely on **Terrain follow** for clearance: its elevation data (about 30 m) is too coarse at a few metres.
- At a few metres even small areas need many photos and flights; check the stats before flying.

#### Adv. Mission Organizers

| Setting | What it does |
|---|---|
| Enable splitting | Divide the mission into several flights |
| Split Missions / Min Flights | The smallest number of flights. Corridor calls it **Min Flights** and splits the line into stretches |
| Max Waypoints | The most waypoints in one flight. Starts at 100 for consumer drones (DJI Fly allows up to 200) and 2,000 for enterprise drones (DJI Pilot 2) |
| Cross-hatch | 2D only. Fly the grid again at 90° |
| Reverse route | Start from the other end; in Orbit, fly counterclockwise |
| Terrain follow | Keep the same height above the ground |
| Terrain Tolerance | Semi with terrain follow. How much the ground must change before a waypoint is added |
| Set Mission Breaks | Corridor only. Click line vertices to force a break between flights |

#### Takeoff Zone

| Setting | What it does |
|---|---|
| Show Takeoff Zone | Shade the ground you can take off from at the right height |
| Show Contours | Draw elevation contours over the survey area or the takeoff circles |
| Tolerance | How much height difference is allowed, shown as **GSD Variance** |
| Launch Offset | Height of what you take off from, if not the ground |
| Same takeoff for all splits | All flights take off from the first flight's start |

#### Safety Actions

| Setting | What it does |
|---|---|
| Finish | After the last waypoint: Return to Home, Hover, or Land |
| RC Lost | If the controller signal is lost: Return to Home, Hover, Land, or Continue mission |

> **Photos in Semi capture:** DJI consumer drones do not start interval photos from the mission file. Set interval capture on the drone before takeoff. In Full capture the mission takes every photo itself.

### Step 3: Preview on map

Click **Preview on Map**. FlyPath draws the route:

- **Pink dashed outline:** the survey area.
- **Yellow lines:** the flight path (each flight gets its own colour when split).
- **Blue circle:** the start. **Coral circle:** the end. **Small numbered dots:** the waypoints.

![The route preview on the map, with the Mission Stats card](docs/images/map_preview.png)

The **Mission Stats** card on the map shows the flight time, batteries, distance, waypoints, photos, front overlap and lines. In Full capture the flight time counts speeding up, braking and the stop at every photo point, as the drone flies it. Once the preview is on the map, changing a setting redraws the route and the numbers straight away. Hover over any setting for a short explanation.

### Step 4: Export

Under **Export Mission**, choose the **Destination**. FlyPath starts on **Send to DJI RC** and then remembers your last choice.

![The Export Mission area, with the RC detected, its missions listed and a preview of the chosen one](docs/images/export_bar.png)

#### Send to DJI RC

FlyPath **replaces** a mission that already exists on the RC; DJI Fly does not show missions it did not create. So first create a waypoint mission in DJI Fly (a 3-point mission is enough), one for each flight you want to send.

1. Connect the RC to your computer with USB and allow file transfer on the RC.
2. Click **⟳ Detect RC**. FlyPath finds the RC and lists its missions by date and waypoint count, each with a picture of its route.
3. If it is not found, click **Locate…** and browse to the RC's `waypoint` folder.
4. Pick the mission to replace. Click its picture to see it larger.
5. If the mission is split, choose the flight in **Mission part**.
6. Click **Replace "…" on RC**.
7. Unplug the RC, then close and reopen DJI Fly.

The mission in DJI Fly on the RC:

![The mission shown in DJI Fly on the RC](docs/images/rc_mission_dji_fly.png)

#### Save to computer

1. Set **Destination** to **Save to computer**.
2. Click **Browse…** and choose a folder (it is remembered).
3. Click **Export KMZ** and confirm the file name.

A split mission is saved as one file per flight: `<name>_1_of_N.kmz`, `<name>_2_of_N.kmz`, and so on.

---

## Your missions on flypath.io

[flypath.io](https://flypath.io) is FlyPath's website: a mission planner in the browser, and the home for your missions.

### What it is for

| | QGIS plugin | flypath.io |
|---|---|---|
| Best for | Planning with your GIS data (layers, selections, DEMs) and sending missions to the DJI RC | Keeping all your missions in one place, sharing them, and planning in any browser without QGIS |
| Works offline | Yes, once installed | No, it is a website |
| Account | Not needed | flypath.io account |

Coming to flypath.io: 2D maps and 3D models made in the cloud from the photos of the missions you fly.

### How the plugin and the website work together

Both use the **same planning engine**. A mission planned in one opens in the other with exactly the same route, waypoints and flights, so you can move between them freely. For example:

1. Plan a mission in QGIS and click **Save to FlyPath…**.
2. Open it on flypath.io to check it, change it, or share it with a client or a pilot.
3. Back in QGIS, open it from **My missions** and send it to the RC.

Opening a mission keeps its saved route as it was; FlyPath only plans it again when you click **Regenerate on Map**.

### Using My missions

Open the **My missions** tab and click **Connect account**. Paste the token from **Plugin token** in your flypath.io account menu. QGIS keeps it in its encrypted password store. Missions in a website project are grouped under that project; the rest are under **Standalone missions**.

![The My missions tab, connected, with saved missions listed](docs/images/my_missions.png)

- **Open mission** loads it into the Planner and centres the map on it.
- **Save to FlyPath…** saves your current plan. After the first save, it updates the same mission on the website.
- **Save as new…** saves a separate copy, in a project of your choice or as a standalone mission.
- If someone changed the mission on the website after you opened it, FlyPath does not overwrite their work. It asks whether to load the latest version, save yours as a copy, or cancel; your local plan is kept.
- Projects are created and renamed on the website.

**Which missions sync?**

| Aircraft and mode | Supported missions |
| --- | --- |
| Consumer or enterprise Waypoint | 2D, Corridor, Orbit, Oblique and Panorama |
| Enterprise System | 2D, Corridor and Smart Oblique |

Sync preserves the selected Matrice 4T sensor. System missions also retain the altitude mode (ALT or AGL) and photo trigger mode. Smart Oblique uses timed capture.

Orbit sync includes rings, splitting and Terrain Follow. Oblique and Panorama missions using the Terrain Follow checkbox stay local. Export them locally or turn off Terrain Follow and regenerate before saving. Smart Oblique can sync with System AGL. Reversed routes from older versions without a saved engine result may not open in QGIS.

For 2D, Corridor, Oblique, and terrain-following Orbit missions, sync also carries **Launch Offset** as `settings.launch_offset_m` (metres, -50 to 50). Older missions without the field use zero. The plugin sends zero explicitly when clearing a saved offset. Positive values mean the takeoff point is higher than the reference ground, so export subtracts that offset from waypoint heights. Flat Orbit, Panorama and enterprise System AGL missions send zero. The plugin advertises `launch-offset-v1` in `X-FlyPath-Sync-Capabilities` so the website can prevent older plugins from opening or changing missions with a nonzero offset.

Sync also carries **Same takeoff for all splits** as `settings.takeoff_reference`: `shared` uses the ground elevation at the first waypoint of the full flown route (after reversal) for every split, while `per_flight` uses the ground elevation at each flight's first waypoint. Older website missions without this field use `per_flight`; new local plugin missions still default to `shared`. The setting is sent for every syncable mission type, though it has no effect while terrain follow is off. The plugin advertises `takeoff-reference-v1` in `X-FlyPath-Sync-Capabilities` so the website can guard terrain-following missions against clients that cannot preserve this choice.

Terrain-following Orbit missions sync with their saved route, `settings.terrain_follow`, launch offset, and takeoff reference. The plugin advertises `orbit-terrain-v1` in `X-FlyPath-Sync-Capabilities` so the website can guard these missions against older clients. Local export still needs an available elevation source to calculate terrain heights.

Enterprise Waypoint missions with a saved engine request and result can sync routes of up to 7,961 waypoints when the engine splits them into multiple flights of at most 2,000 waypoints each. Survey polygons and other mission routes retain the 2,000-point sync limit. The plugin advertises `large-waypoint-routes-v1` in `X-FlyPath-Sync-Capabilities`. Mission detail downloads allow up to 8 MiB and a 60-second timeout; large uploads also use that timeout. Library and other replies retain the 2 MiB limit and 20-second timeout.

Not connected yet? The tab explains what an account adds and links to [flypath.io/register](https://flypath.io/register/).

---

## Supported drones

| Drone | Status |
|---|---|
| DJI Mini 4 Pro | Verified with a mission made on the RC2 |
| DJI Mini 5 Pro | Community-verified |
| DJI Air 3 | Field-test reports wanted |
| DJI Air 3S | Field-test reports wanted |
| DJI Mavic 3 Classic | Field-test reports wanted |
| DJI Mavic 3 Pro | Field-test reports wanted |
| DJI Mavic 4 Pro | Field-test reports wanted |
| DJI Lito X1 | Community-verified (with the DJI RC 2) |
| DJI Matrice 4E (DJI Pilot 2) | Verified on the DJI RC Plus 2: every mission type, System and Waypoint mode |
| DJI Matrice 4T (DJI Pilot 2) | Checked in DJI Pilot 2 on the DJI RC Plus 2: System and Waypoint missions for Wide, IR and Wide + IR; flight reports wanted |
| DJI Matrice 4D (DJI Pilot 2) | System and Waypoint missions checked in DJI Pilot 2 on the DJI RC Plus 2; flight reports wanted |
| DJI Matrice 4TD (DJI Pilot 2) | Checked in DJI Pilot 2 on the DJI RC Plus 2: System and Waypoint missions for Wide, IR and Wide + IR; flight reports wanted |
| DJI Matrice 3D (DJI Pilot 2) | System and Waypoint missions checked in DJI Pilot 2 on the DJI RC Plus 2; flight reports wanted |
| DJI Matrice 3TD (DJI Pilot 2) | Checked in DJI Pilot 2 on the DJI RC Plus 2: System and Waypoint missions for Wide, IR and Wide + IR; flight reports wanted |
| DJI Matrice 30 (DJI Pilot 2) | System and Waypoint missions checked in DJI Pilot 2 on the DJI RC Plus 2; flight reports wanted |
| DJI Matrice 30T (DJI Pilot 2) | Checked in DJI Pilot 2 on the DJI RC Plus 2: System and Waypoint missions for Wide, IR and Wide + IR; flight reports wanted |
| DJI Mavic 3E (DJI Pilot 2) | System and Waypoint missions checked in DJI Pilot 2 on the DJI RC Plus 2; flight reports wanted |
| DJI Mavic 3T (DJI Pilot 2) | Checked in DJI Pilot 2 on the DJI RC Plus 2: System missions for Wide, IR and Wide + IR, Waypoint missions for Wide and IR; flight reports wanted |
| DJI Mavic 3M (DJI Pilot 2) | Checked in DJI Pilot 2 on the DJI RC Plus 2: System missions for RGB and RGB + Multispectral, Waypoint missions for RGB; flight reports wanted |

> The DJI Mini 3 and Mini 3 Pro have no waypoint missions in DJI Fly, so they are not supported. Of the Mavic 3 family the Mavic 3 Classic and Mavic 3 Pro are supported. On the Air 3, Air 3S, Mavic 3 Pro and Mavic 4 Pro, select the wide (main Hasselblad) camera for mapping. The Mavic 3 Classic and Mavic 3 Pro pair with a DJI RC, RC-N1 or RC Pro: use Save to computer if Send to DJI RC does not find the controller.

If DJI Fly or DJI Pilot 2 rejects a mission on one of the "reports wanted" drones, please [open an issue](https://github.com/dronnix-io/FlyPath/issues) so we can fix it.

---

## Requirements

| Requirement | Details |
|---|---|
| Operating system | Windows 10 / 11 or Linux |
| QGIS | 3.34 or later, including QGIS 4; tested on 3.44 and 4.0 |
| Drone | One of the [supported drones](#supported-drones) |
| Controller | DJI RC2, for sending missions over USB |
| Python libraries | Shapely 2.1+ and pyproj 3.7+, included with current QGIS releases |

Planning works offline once the plugin is installed. Terrain follow needs an internet connection while planning, unless you select your own DEM.

---

## Installation

### Option A: QGIS Plugin Manager (recommended)

1. In QGIS go to **Plugins > Manage and Install Plugins**.
2. Search for **FlyPath** and click **Install Plugin**.

### Option B: Install from ZIP

1. Download the latest `FlyPath-<version>.zip` from the [Releases](https://github.com/dronnix-io/FlyPath/releases) page.
2. In QGIS go to **Plugins > Manage and Install Plugins > Install from ZIP**.
3. Select the ZIP and click **Install Plugin**.

### Option C: From source

```shell
git clone https://github.com/dronnix-io/FlyPath.git
cd FlyPath
python tools/vendor_engine.py
```

The last command fetches the planning engine the plugin needs. Then copy or link the `FlyPath` folder into your QGIS plugins folder:

```
Windows: C:\Users\<you>\AppData\Roaming\QGIS\QGIS3\profiles\default\python\plugins\
Linux:   ~/.local/share/QGIS/QGIS3/profiles/default/python/plugins/
```

Enable it under **Plugins > Manage and Install Plugins > Installed > FlyPath**. See [CONTRIBUTING.md](CONTRIBUTING.md) for building the ZIP and running the checks.

### Open the plugin

Go to **Plugins > FlyPath > FlyPath**, or click the FlyPath icon in the toolbar. The panel has three tabs: **Planner**, **My missions** and **About**.

---

## Known limitations

- Tested on Windows 10 / 11 and Linux. macOS is planned.
- Sending to the RC needs a DJI RC2 over USB, with one existing DJI Fly mission for each flight you send. Sending to the DJI RC Plus copies the mission to its Download folder; import it in DJI Pilot 2.
- AGL (terrain follow) System routes write WGS84 heights, converted from the DEM's sea-level heights. Fly your first AGL mission over open ground and check the heights Pilot 2 shows.
- Enterprise Waypoint missions with photo points 15 to 20 m apart (thermal missions, for example) on the Matrice 4E and 4T, Mavic 3E and 3T, and Matrice 3D and 3TD can take 3 to 7 % longer in Pilot 2 than FlyPath shows. Allow for it when you plan batteries.
- The Matrice 4D and 4TD, Matrice 3D and 3TD, Matrice 30 and 30T, and Mavic 3E, 3T and 3M can be saved to flypath.io once the website adds them. Until then, export them as a KMZ or send them to the RC Plus.
- Terrain follow uses a bare-earth elevation model of about 30 m, so it does not see trees or buildings. Heights are measured from takeoff at the first waypoint of each flight.
- Oblique terrain follow works out where the camera looks at takeoff level, so on steep slopes the photo centres move a little. Oblique and Panorama missions with Terrain Follow cannot be saved to flypath.io yet; terrain-following Orbit missions can.
- Panorama terrain follow sets a height at each point only, so the drone climbs or descends in a straight line between points. Over a ridge between two points, keep a safe altitude.
- Panorama missions work with DJI Fly drones and enterprise drones in Waypoint mode. FlyPath takes the photos; stitch them with panorama software.
- Low-altitude missions (below 30 m for mapping, 10 m for Orbit and Panorama) cannot be saved to flypath.io yet. Export them as a KMZ or send them to the RC.
- Corridor and 2D missions always look straight down. Mission Breaks go on the centre line's existing vertices.

---

## Contributing

Contributions are welcome. Fork the repository, create a branch, and open a pull request against `main`. [CONTRIBUTING.md](CONTRIBUTING.md) explains the checks to run before you push.

For bugs and ideas, use the [issue tracker](https://github.com/dronnix-io/FlyPath/issues).

### From inside the plugin

A links bar at the bottom of the panel opens the GitHub repository, bug reports, feature requests, the contributing guide, the docs and flypath.io:

![The FlyPath panel footer with links to GitHub, bug reports, feature requests, contributing, docs and flypath.io](docs/images/community_footer.png)

The **About** tab describes FlyPath's mission, what it supports now and what is coming next, with buttons to report a bug or request a feature.

### Project structure

```
FlyPath/
├── flypath.py                  # QGIS plugin entry point and the three tabs
├── flypath_dialog.py           # Planner panel, preview and export
├── survey_controller.py        # Survey area drawing, layers and selection
├── orbit_controller.py         # Orbit (3D Model) circle, rings and controls
├── planning_adapter.py         # Requests to and results from the planning engine
├── flypath_engine/             # Planning engine and KMZ writer (fetched by tools/vendor_engine.py)
├── terrain.py                  # Terrain follow heights
├── takeoff_zone.py, contours.py
├── preview_layers.py           # Map preview layers
├── mission_export.py, wpml/    # Mission export through the engine and atomic saves
├── controller_storage.py       # Finding and writing missions on the DJI RC
├── flypath_library.py          # My missions tab
├── website_sync_controller.py  # Saving to and opening from flypath.io
├── flypath_sync.py, flypath_credentials.py
├── about_tab.py                # About tab
├── hardware/                   # Drone list
├── tools/, tests/
└── docs/images/                # README pictures
```

---

## License

FlyPath is licensed under the **GNU General Public License v3.0**. See [LICENSE](LICENSE).

The planning engine bundled in the plugin ([flypath_engine](https://github.com/dronnix-io/flypath_engine)) is Apache 2.0, except its KMZ writer (`flypath_engine/wpml`), which stays GPL v3 like the plugin it came from.

---

## About Dronnix

[Dronnix](https://www.dronnix.com) is a drone mapping and geospatial AI company, working on solar panel inspection, agriculture, urban growth monitoring, construction progress and large-scale mapping.

FlyPath is free and open source, made to support the drone mapping community. Its website is [flypath.io](https://flypath.io).

**Contact:** [salar@dronnix.com](mailto:salar@dronnix.com)
