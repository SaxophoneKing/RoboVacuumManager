# Vacuum Manager

Zone-first Home Assistant card for an existing Roborock integration. Vacuum Manager uses Home Assistant's device and entity registries; it does not pair with the vacuum, ask for credentials, connect to the Local Server separately, or poll the robot in the background. Live Space jobs verify the active map through the existing Roborock coordinator. It works with whichever connection the existing Roborock integration uses, including a working local-server setup. This release binds one vacuum and one map per Home Assistant instance. Other brands are out of scope. Existing native Roborock segments can be used for Space cleaning; changing robot boundaries requires a verified local writer.

## Install through Home Assistant

1. Back up your Home Assistant installation and leave your current vacuum dashboard in place.
2. With a tagged release published, go to **Settings → Marketplace → Add from link**. Enter the project's public GitHub repository address, connect GitHub if prompted, and select **Integration** if asked. Install the intended release; restart Home Assistant only if prompted. The public repo requires no Home Assistant files, credentials, or snapshots.
3. Under **Settings → Devices & services → Add integration**, choose **Vacuum Manager**. Select an enabled vacuum from the existing Roborock integration. Choose its map image; only images from the same device and Roborock config entry are offered. If none appear, enable the Roborock map image in Home Assistant first. No commands are sent during setup.
4. Reload the browser so Home Assistant loads the bundled card. Add **Vacuum Manager** on a separate test dashboard, or use the **Manual** card example below. No manual JavaScript resource or access to the Home Assistant filesystem is needed.

```yaml
type: custom:vacuum-manager-card
dry_run: true
```

## Map display and calibration

The map itself is an image from the existing Home Assistant entity. Showing the image does not mean its pixel-to-robot transform is available. The card looks for a valid three-point `calibration_points` list from the exact configured image first. The card still displays the map and status if no transform is available, but it cannot prepare or send a zone.

If the image does not expose valid calibration metadata, enter calibration in **Settings → Devices & services → Vacuum Manager → Configure → Optional local calibration (JSON)**. Use measurements for that exact uncropped source image. Input is an array of exactly three noncollinear pairs; each pair has a `map` and a `vacuum` object, and each object has numeric `x` and `y` fields. The syntax below is **synthetic**, not valid for calibrating your robot:

```json
[
  {"map":{"x":10,"y":20},"vacuum":{"x":1000,"y":3000}},
  {"map":{"x":90,"y":20},"vacuum":{"x":2000,"y":3000}},
  {"map":{"x":10,"y":80},"vacuum":{"x":1000,"y":2000}}
]
```

This version only discovers images from the built-in Roborock integration on the selected device. It does not auto-bind a camera or a different integration's map. Do not reuse calibration for a different image, crop, map, or rotation. Map image changes in position or scale can require recalibration even if the pixel dimensions stay unchanged. All bindings and options are local to HA. Only static application JavaScript is served by this integration's asset route. Do not post device details, map screenshots, calibration, or diagnostics containing your map coordinates in public issues.

## Changes in v0.1.2

- Zone move and resize gestures keep their original map transform and save the last displayed rectangle on release. Resize handles keep the opposite corner in place and can slide along a map limit rather than stopping the whole diagonal gesture.
- The package includes the Vacuum Manager icon for Home Assistant under `custom_components/vacuum_manager/brand/`.

## Preview, then an optional supervised test

- **Preview only is on by default**. Press **+ Add Zone** to place a rectangle in the visible map. Drag the box to move it or drag a corner to resize it. A box can cross the image edge slightly, but must still overlap the image. Press Play; it must only show the requested footprint and command, without movement or settings changes. Verify the shape and coordinates against a known-good map source. Open **Build & zone diagnostics** to check that the card and backend show the same version and build prefix. The build ID is a source fingerprint, not the Git commit SHA.
- To attempt a live run, first enter the verified map image width and height in **Configure**. If the card reports an active map, enter the exact reported state for the intended map. Otherwise only use the single-map toggle if your vacuum genuinely has one saved map. Do not enable live testing when calibration or active-map identity is in doubt. Turn off the integration's **Preview only** option, remove `dry_run: true` if set on the card, and reload the browser. The card checks target/binding and current HA permissions before dispatch.
- Supervise the first real job: one clear rectangle, one pass, current robot settings. Stop or dock via the existing controls if the behavior differs. After **Stop** the **Return to dock** button remains available while the vacuum is idle away from the dock. While the robot is returning, the button is visible but disabled. Named settings are applied before start and can persist on the vacuum. The integration does not restore global settings afterward or manage concurrent requests from other clients.
- Zone dispatch uses the Roborock `app_zoned_clean` command via Home Assistant; support must be confirmed on each model/firmware. Zone resume uses the zone-specific command and is limited to jobs started in that card session. No whole-floor start fallback is sent by the card. Switch back to preview after a map change or an unexpected result.

## Robot-map draft (v0.3.5)

Open the admin **Room Editor**, then **Start from robot map**. It seeds the working draft from the native segments on the active Roborock map cached in Home Assistant. Existing Home Assistant divisions and Area assignments are not imported. If the robot reports traversable floor without a segment label, it starts as a separate selectable zone rather than being discarded or assigned to a neighbor.

- **Divide:** Select a zone and mark two endpoints across the intended doorway or transition. The line may cross obstacles or span gaps. Only the selected zone is edited; the preview shows both resulting zones. Islands that are not cut stay intact. A conservative straight carpet fit or the original robot divider can appear as an explicit alternative when it is nearby and valid. **Drawn line** is the default. **Keep current zones** cancels without changing the draft.
- **Merge:** Select a zone, choose **Merge**, then select the second zone. Review the union before applying. A zone may own separate floor pieces; merging never fills in walls, obstacles, or other zones. To rebuild a hallway, split off the hallway pieces at the intended doorway and entry transitions, then merge the hallway pieces across the misplaced divider.
- **Undo** reverses the last working edit. **Save draft** checks that every point of the verified floor is assigned once, then stores the geometry separately in Home Assistant. **Reload saved draft** reopens it. A changed map frame or footprint blocks stale edits; restore the matching map or explicitly start a fresh draft. Starting over does not replace the saved draft until you save again.

This workspace does not link Areas, publish a layout, change the household card, start cleaning, or write to the robot. The previously published layout remains active. **Open published layout tools** switches to the legacy workflow; it does not import either workspace into the other.

## Adaptive room coverage (v0.2.3)

Open **Settings → Devices & services → Vacuum Manager → Configure → Open the admin Room Editor**, or `/vacuum-manager-rooms`. The household card stays Zone Cleanup first and does not depend on room drafts.

1. Check that the teal contour follows the robot-reported floor and that previously saved assignments align. The editor uses the selected saved map's **raw V1 floor cells** and the rendered image from the same already-cached Core frame. It does not send robot commands, initiate map requests, trace image colors or send floor data off Home Assistant. Previous layouts on a matching binding are loaded without rewriting them.
2. Use **Trace room** to draw a room and then assign it once in **Selected on map** or **Area Assignments**. This claims all traversable parts inside the outline, even disconnected patches. A void that crosses the edge remains a void outside it; overlaps with other rooms still need resolution. Use **Divide** on the dashed boundary to split a room or **Merge** for rooms sharing a boundary edge.
3. Published boundaries and Home Assistant Area assignments stay fixed while displayed floor clips to the verified footprint. Open the editor or choose **Refresh map** to use the latest cached frame. An idle editor also rereads when Home Assistant reports a new map image state. If a chair moves and the same map frame reports the floor as traversable, the floor inside one saved boundary reappears in that room with no republish. Floor inside none or more than one is flagged. Refresh rechecks any draft on the same frame and saved revision, but clears the old undo history. A different map, crop, or transform is not silently adopted. The robot's own no-go areas are outside the footprint; carpet, no-mop restrictions, and transient object markers do not themselves remove vacuumable floor.
4. Click **Overlap N** or **Void N** on the map or under **Area Assignments**. The same patch is selected in both places. The picker lists every claimant by room number for an overlap (including unassigned outlines), or nearby rooms for a void, then a divider and unused Home Assistant Areas, then **Create New Room**. An overlap transfer gives the selected patch to one room and removes it from the other claimants. If you choose an unassigned outline, assign it a Home Assistant Area before publishing. Empty draft remnants disappear and visible room numbers close up; published outlines temporarily outside the traversable floor remain saved but are not listed as active rooms. A new Area is created only after the publish checks pass. No devices or entities are added to it.
5. **Review layout → Publish layout** becomes available only with no overlaps or voids. The server rechecks the current map, footprint, layout revision and room assignments before it creates any Areas or saves the layout. A shared edge or point is not overlapping floor area. The editor always saves the layout in Home Assistant. Optional native sync is a separate step after the save; publishing never starts cleaning.

**Compatibility and testing:** The Room Editor adapter is limited to the saved-map V1 cache in the Core 2026.12.3 Roborock integration as reviewed, with `python-roborock==7.26.1`, `vacuum-map-parser-roborock==0.1.5`, and `vacuum-map-parser-base==0.1.5`. Shapely is an automatically managed integration dependency. The editor rejects missing, failed, inactive, ambiguous, or unsupported frames. If a frame includes `SCAN` or unknown raw cell classes, the editor can show known floor but cannot publish. Do not bypass that gate. Test the installed build on the intended hardware and browser before promoting the release. Take a Home Assistant backup before publishing the new room format; v0.2.2 and earlier do not understand the new published format. Old layouts saved with clipped room geometry cannot recover erased boundaries automatically; use **Retrace selected room** to restore the intended boundary without changing its assigned Area.

**Live acceptance check:** Trace and assign Dining Room once with the furniture in place; only enclosed traversable patches should be cleared. Move a chair, run a normal cleanup, then refresh after Home Assistant receives its next map frame. If the robot reports the newly open floor within the same frame, verify the Dining Room shading expands and the saved room revision and Area stay the same. Move the chair back and check the reverse if the robot reports it as blocked. Check the robot's cleaning path separately. These editor checks do not start, schedule, or dispatch cleaning. If the robot only changes its path or obstacle markers, there is no confirmed floor-grid change for the editor to display.

## Align shared boundaries to surface changes (v0.2.7)

Resolve all coverage issues first. **Find surface changes** looks for distinct carpet edges near shared room boundaries. If it misses one, use **Pick transition on map** and click near the measured edge. This can show multiple candidates or fit across a partial scan. Select a highlighted line or its room-pair button. In the preview, dashed white is the current boundary, magenta is the measured edge, and solid cyan is the proposed alignment.

**Auto (straight first)** locates both ends of the shared boundary on the traversable map, then tries one straight segment at any angle. It ignores small scan irregularities and can extend a clear partial scan to both joins. Exterior joins can slide a short distance along the same wall; interior and third-room joins stay fixed. Auto uses a bend only when the scan supports one. Choose **Straight**, **Curve**, or **Angled** to override it, then select **Preview fit**. For **Angled**, choose 1–5 corners. **Straight** never adds hidden tapers. A rejected preview explains the join or geometry check that blocked the fit. Both rooms must retain complete, exclusive coverage of their combined floor.

Use **Draw alignment** when the scan is missing or unsuitable. Click the shared room boundary and select the room pair. Choose a shape and mark both ends near the existing joins; for **Angled**, mark the corners between the ends, and for **Curve**, mark a control point between the ends to pull the curve toward it. Then select **Preview fit**. **Apply to draft** changes both rooms together without changing their Home Assistant Area assignments. **Undo edit** reverts the draft edit. Nothing is saved until **Review layout → Publish layout**; no robot write is made while editing the draft.

Automatic detection uses a carpet mask in supported cached Roborock V1 maps. It cannot distinguish two hard-floor materials, such as tile and wood. Draw alignment and other Room Editor tools do not rely on a usable carpet mask.

## Space Cleaning and Home Assistant Assist (v0.3.0)

1. In the admin Room Editor, **Review layout → Publish layout** once after upgrading. Existing Area assignments are reused. The publish check still requires every traversable point to belong to exactly one room; a new publish records the calibration and current footprint for live cleaning.
2. In the card, switch from **Zone Cleanup** to **Spaces**. Tap on the map or use name buttons to select multiple spaces. Choose **Vacuum**, **Mop**, or **Vacuum + Mop**, set passes, and use **Preview plan**. The route and command are shown in the card's diagnostics. After republishing or updating an Area, use **Refresh Spaces**. Play becomes Pause, Stop, and Return to dock while cleaning. A card-started paused job can resume using its native segment or zone command when the card's standard map guard is satisfied.
3. Use the default Home Assistant Assist conversation agent with an English pipeline. Expose the configured Roborock vacuum to Assist. Vacuum Manager installs `custom_sentences/en/vacuum_manager_spaces.yaml` and registers intent handlers on startup, without replacing a preexisting different file. No script or sentence file per space is needed. The pattern is **`[vacuum|mop|clean] the [Space name/alias]`**, e.g. **Vacuum the kitchen**, **Mop the galley**, or **Clean the kitchen and the dining room**. Set aliases on the corresponding Home Assistant Area. Names and aliases resolve from the current Area registry every time, including between republish operations. An unknown or ambiguous name sends no command through Vacuum Manager. In Preview only, verify the Assist response begins with “Preview only”; if a built-in intent or an existing automation answers instead, review sentence conflicts before enabling motion. Use the integration's **Preview only** setting to dry-run Assist and automations as well as the card; card `dry_run` applies only to the card.

The `vacuum_manager.clean_spaces` action accepts one or more Area IDs, `mode` (`vacuum`, `mop`, or `clean`), optional `passes` (1–3), and optional `dry_run`. It can return the plan (or request) as response data. For example, from Developer Tools → Actions:

```yaml
action: vacuum_manager.clean_spaces
data:
  spaces: [kitchen, dining_room]
  mode: clean
  passes: 1
  dry_run: true
```

**Execution:** Native cleaning is used when the entire selection is the exact union of verified current robot segments. Otherwise the planner tries up to five rectangular zones, checking total coverage and zero area in unselected traversable spaces. A boundary the planner cannot represent is rejected, not approximated. Restrictions stay on the robot; paths to the target may cross other rooms. Live commands refresh the active robot map without switching maps, require the vacuum to be idle or docked, and recheck permissions and the requested mode. Modes depend on a recognized Roborock cleaning-mode select option. No silent downgrade or whole-floor fallback is sent. A mode change may persist on the robot; a timed-out cleaning request is not automatically resent. If a shifted footprint causes a refusal, review coverage and republish before cleaning.

**Robot rooms & Assist (v0.3.1):** In the admin editor, open **Open published layout tools → Robot rooms & Assist → Check robot-room links**. This compares the published layout and its Home Assistant Areas with the cached native segments. A segment ID is not a durable Area binding: cleaning resolves the current native geometry each time. The check shows exact native matches and examples using unique Area names and aliases. For a published Area with no exact match, use the card’s **Preview plan** to see whether a spill-free zone plan exists. If the saved map frame has changed, the check still lists current robot segments but does not assume links to the older layout.

To use a native boundary in a compatible draft, choose its segment to preview it on the map, select the corresponding draft room, then choose **Use outline for selected room**. This replaces only that room's draft outline, retaining the Area assignment. Resolve any coverage issues or undo the edit. No command, Area creation, or layout save occurs until a separate user action. The new outline represents observed native traversable geometry, not hidden or blocked floor. This is not automatic map recovery or a new robot-map writer.

**Preview robot changes (v0.3.4):** Open **Room Editor → Open published layout tools → Robot rooms & Assist → Preview robot changes**. This compares the layout currently in the editor (including a complete, unpublished draft) with the active robot map cached in Home Assistant. The drawn layout is the default. For a supported nearby divider alternative, the editor overlays the drawn line in dashed white, the robot line in magenta, and only the floor that would change owner in orange. **Keep drawn division** dismisses that choice for the current session without changing the draft. **Use robot division** transfers only the highlighted patch between the named Areas in the draft, checks exact coverage, and recalculates the plan. **Undo edit** restores the previous draft. Area IDs, aliases, and the saved layout are unchanged until a separate publish. No LocalRock app is required.

The review does not offer sub-cell scan noise, arbitrary dividers within an Area, or remote dividers as replacements. Review any remaining disagreements in the simulated steps or unresolved-piece list; a junction with weak or missing robot labels may need a manual Room Editor adjustment rather than an automatic choice. The preview shows proposed splits in cyan and removed dividers in magenta. Already-matched segments are protected. Grid cell positions in diagnostics are one-based from the top left of the verified map.

The planner tests straight and diagonal dividers at the intended Area transitions. For a segment with detached components it can model one continuous cut through one component, or a merge along a real shared edge. It never draws a bridge or assigns real robot IDs to simulated results. Any edit that assumes how disconnected floor keeps its label is explicitly marked as simulation only. A temporary merge of up to three adjacent unmatched pieces is shown only when the simulation fully resolves the affected group. A candidate that changes traversable cell-centre ownership when rounded, crosses an unrelated Area, or needs an unsupported cut stays unresolved. The search is bounded and does not predict firmware acceptance.

This reconciliation workflow reads the cached map and edits only the local draft when explicitly requested. It never sends a robot or server map write, creates Areas, changes permanent restrictions, or starts cleaning. A future writer must reload and verify the actual map after each edit; the live native-clean matching rules are unchanged.

**Native boundary sync:** During admin review, **Preview robot sync** checks whether the draft already matches or can be represented as one native straight split or adjacent merge. **Try verified native room sync on publish** is opt-in and stays read-only if no compatible writer is registered or Preview only is enabled. The standard Core Roborock backend used here exposes map read-back, not a verified Qrevo 2 Pro boundary writer. On that setup the layout stays in Home Assistant, and matching native segments or spill-free zones remain available for cleaning. A local adapter can optionally register `vacuum_manager.native_boundary_writer` in `hass.data`, accepting `entity_id`, `map_flag`, `operation`, `frame_digest` (SHA-256 of the baseline raw frame), and the Home Assistant `context`. The adapter must check the target/frame, issue one verified device-specific write, and return only after a terminal outcome; raise on uncertainty. Vacuum Manager saves the layout before invoking it, and checks a fresh robot map before marking it synced. If read-back is unconfirmed, the editor requires a new reviewed publish to recheck; it does not auto-retry the write. No virtual walls or no-go areas are ever submitted.


## Release and update

This repository is distributed as a single integration with bundled JavaScript for the card and room editor under `custom_components/vacuum_manager/www/`. Keep both bundles and the build metadata in git. A trusted reviewer can regenerate and check them locally or in a Codespace:

```sh
python3 -m pip install shapely==2.1.2 Pillow  # development test environment only
python3 scripts/build.py
python3 scripts/build.py --check
python3 -m unittest discover -s tests
node --test tests/*.test.mjs
node --check custom_components/vacuum_manager/www/vacuum-manager-card.js
node --check custom_components/vacuum_manager/www/vacuum-manager-rooms.js
```

Commit both the source and generated files, then publish a GitHub Release tagged with the same version as `manifest.json` (`v0.3.5` for this release). This layout installs from the tagged source, with no separately attached installer ZIP. Use the public repository's release in Marketplace, not a personal or prototype archive. Keep updates user-initiated. On updates, follow any restart prompt, refresh the browser, and compare both build stamps. Test in preview before using live controls again. If you manually added an old Vacuum Manager JavaScript resource as a workaround, remove only that old resource so the bundled card can load; leave other resources, including Xiaomi, in place.

This project is intended as a first test release; device and browser behavior must be validated on the target HA installation. Removed or renamed devices may require readding the Vacuum Manager entry if their upstream registry identity changes; normal entity ID renames keep the stored registry identity. No connection to the vacuum or GitHub is needed to build the bundle. Home Assistant Marketplace does need access to GitHub to install or check updates; the vacuum does not.
