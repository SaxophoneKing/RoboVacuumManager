# Vacuum Manager

Zone-first Home Assistant card for an existing Roborock integration. Vacuum Manager uses Home Assistant's device and entity registries; it does not pair with the vacuum, ask for credentials, connect to the Local Server separately, or poll the robot in the background. Live Space jobs verify the active map through the existing Roborock coordinator. It works with whichever connection the existing Roborock integration uses, including a working local-server setup. This release binds one vacuum and one map per Home Assistant instance. Other brands are out of scope. Existing native Roborock segments can be used for Space cleaning. Room editing and publishing are local to Home Assistant; they do not alter robot boundaries. Native map writes are paused in this release.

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

## Room Editor

Open **Settings → Devices & services → Vacuum Manager → Configure → Open the admin Room Editor**, or `/vacuum-manager-rooms`. The Room Editor is separate from the household card.

1. **Start from robot map** starts a fresh draft from the native segments of the active Roborock map already cached in Home Assistant. It never imports published Home Assistant boundaries or Area assignments. Traversable floor without a robot segment label starts as its own selectable zone. A saved v0.3.5 robot-map draft can also be reopened; starting fresh does not overwrite it until you save.
2. Select a zone and choose **Divide**. Mark two endpoints across the zone at the desired doorway or transition, including across holes or obstacles if necessary. Review both sides before applying. The drawn line stays the default. A nearby carpet transition or original robot divider is offered only when it passes the same coverage checks. Two different hard-floor materials are not detected from the carpet mask.
3. Use **Merge** to select and combine two zones. The preview shows the result without adding floor between isolated pieces. To fix a divider in the middle of a hallway, split the adjoining zones at the actual doorways and merge the resulting hallway pieces. **Undo** reverses the last unsaved edit.
4. Choose **Assign Areas** after editing. Select an existing Home Assistant Area for each zone or choose **Create New Area…**. This only plans an Area until publish; it does not add devices, entities, or aliases. If you return to Divide/Merge and change an assigned zone, only affected assignments are cleared; check and reassign those zones before publishing.
5. **Save draft** stores the verified shapes and draft Area choices, without touching the active layout. **Reload saved draft** restores them. When all zones are assigned, select **Review saved draft → Publish layout locally**. Publishing rechecks map identity, exact coverage, Areas, and both revisions. It creates any planned Areas and replaces the local layout used by Spaces and Assist. No robot map changes or cleaning commands are sent. A previously published layout remains active until you explicitly publish a replacement.

Tracing, retracing, and the separate published-layout editor are retired. The editor uses the saved-map V1 cache in the reviewed Core 2026.12.3 Roborock integration (`python-roborock==7.26.1`; `vacuum-map-parser-roborock==0.1.5`; `vacuum-map-parser-base==0.1.5`). The cached PNG and floor grid must align. Unknown or scan-only cells, a changed footprint, stale revisions, gaps, overlaps, or out-of-footprint geometry block publish. When a saved draft no longer matches the footprint, restore that map or start a fresh draft; the editor will not transplant shapes to the new map.

Back up Home Assistant before your first publish. In Preview only, check that your assigned Areas appear under **Spaces** after refreshing the card, and confirm the plan before attempting live cleaning. Exact native segments can be used when available; edited Areas still depend on the existing spill-free zone planner when they do not match the robot’s segments.

## Native sync check

Room Editor labels now run **Zone 1, Zone 2, …** in the saved draft order, including floor that was unlabeled at import. Merge closes the gap; Divide appends a new number. These are display labels only: saved region IDs, Roborock segment IDs, and Area links do not change when the numbering changes. Existing drafts need no migration or republish.

With a published layout and the same active map, open **Room Editor → Check native sync**. This requests a fresh map and room-table read over the configured Home Assistant Roborock integration. No additional login or LocalRock app is required for the check. The report compares the published revision (not unsaved edits), lists exact native matches and observed names, and simulates splits and merges. A Space covering several whole segments is not a one-to-one naming match. Projected segment IDs in the simulation are placeholders, not robot IDs. If the map or footprint changed, the report will not use it to plan edits against the old layout.

**First boundary edit (v0.3.8):** A separate search now looks for one useful split or merge on the current robot segment IDs, even when the full plan is blocked. It excludes already matched segments and requires an exact straight split or an adjacent merge that does not delete a published divider. It shows overlapping Spaces, floor-piece counts and any rejected checks by segment. The candidate edge can be shown on the map when the editor is displaying the unchanged published draft. This model does not choose firmware commands or assume future segment IDs.

**Divides across fragmented segments (v0.3.9):** Detached floor no longer blocks checking a straight divider on the connected piece it actually cuts. The preview keeps untouched detached pieces whole when their published owners identify one output. It does not extrapolate the cut across them or remove them from published coverage. If some pieces cannot be placed, the report shows a connected-floor-only candidate without claiming an exact match for either full Space. Robot-side ownership of any detached floor would require map read-back after a future write. The separate full-layout simulator and merge checks keep their existing rules.

**Finite divide diagnostics (v0.3.10):** The first-edit search tries the published divider's actual endpoints before considering a longer stroke across aligned spans. It checks whether that finite cut separates the connected floor into two pieces, preserves the published Space boundaries, and still works after coordinate rounding. Expand a segment in the native sync report to view a sample of tested strokes, interior floor spans, resulting piece counts, and rejection reasons. On an unchanged published draft, **Show stroke on map** overlays both endpoints and the crossed floor, including for a rejected stroke. It does not test an infinite extension across the room or alter published floor.

**Stroke error diagnostics (v0.3.11):** Endpoints are retained even when the geometry engine cannot finish a cut. Expand the segment and use **Show stroke on map** to inspect the line. The report identifies the failed operation, distinguishes an unavailable piece count from a one-piece result, and keeps crossed floor visible when it can be measured. This does not relax the native geometry checks or change the published layout.

**Ownership and aligned spans (v0.3.12):** The first-edit checker now assigns each published Space to a proposed cut side and then verifies both complete sides at the existing map precision. It no longer clips each Space against both sides to determine ownership. Aligned spans of the same divider can be tried as one finite stroke, even across separate connected pieces. Every crossed component must independently reproduce its two published sides; rounding must not move the published boundary or change which components are crossed. Detached pieces outside the stroke stay in published coverage. A joined preview models two Space groups, not a new native room for every piece shown.

**Two zone groups (v0.3.13):** A Divide can cut a connected floor component into more than two polygons. It groups whole pieces into two zones by the finite divider, proves that the groups cover the cut component without overlaps, and verifies them against the published Spaces before checking coordinate rounding. The report shows the piece count per published group even if rounding later fails. A stroke that crosses outside the selected native segment or has ambiguous side ownership remains blocked. The geometry preview does not edit any previously published zone or detached patch.

**Floor ownership diagnostics (v0.3.14):** A rounding-rejected stroke now reports changed robot floor-cell owners, ambiguous centres, and affected partial cells. It is labelled **Grid-equivalent** only if those counts are all zero on the checked component and the stroke stays within its native segment. This is a diagnosis, not a relaxation of the exact boundary check. For a published ownership rejection, expand the segment and show the stroke to see the wrong-side floor patches in magenta when they can be measured. Red and orange mark changed or uncertain rounding cells respectively. Neither check updates the published layout or the vacuum.

**Grid-verified previews (v0.3.15):** When polygon equality fails, the first-edit report can preview a divide only if both the unrounded and rounded cuts preserve published ownership on the robot floor grid. Changed owners, ambiguous centres, affected partial cells, out-of-segment strokes, or detached pieces without a single published owner block that preview. The output is explicitly grid-verified, not an exact polygon match, and is not an input to live writes or merge planning. Published shapes and Area assignments are unchanged.

**Native divide dry run (v0.3.16):** A verified first divide now shows the active map flag, V1 map index when reported, published layout revision, native segment, and the exact rounded endpoints in robot millimeters. The displayed `split_segment` JSON uses the wrapped `data` and `need_retry` format from the LocalRock encoder at `4351a7d`. The map flag and layout revision identify the checked snapshot and do not belong in the split parameters. No payload is shown for a merge, an unresolved preview, or a previously unconfirmed write. There is no send action. Firmware acceptance and Home Assistant's handling of the final reply remain unverified; a `["retry"]` acknowledgement is not a completed edit.

**Native divide reply handling (v0.3.17, offline only):** An internal exchange is tested against a fake local connection. It subscribes before making one send attempt and keeps listening on that connection when a matching `["retry"]` or `"retry"` arrives. Only a recognized terminal reply for the same request ID can report acceptance or refusal. A timeout, disconnect or send failure after dispatch starts leaves the outcome unknown; the exchange does not resend or switch transports. An accepted reply does not verify the split, and an unknown outcome does not mean it failed. Both require a fresh native map read-back before any subsequent write.

That release adds no real transport adapter, Home Assistant action, or send button. The tests use synthetic decoded replies, not captures from this firmware. A future adapter must show that it can deliver both replies from one authenticated local session without using the stock first-reply/fallback path, and a live workflow must revalidate the active map and published revision and verify the result from a fresh map before committing any sync state.

**Direct LAN session check (v0.3.18, passive):** On an admin account, open **Room Editor → Native sync check → Check LAN session**. This reads the current direct-connection flag from Home Assistant's bound Roborock V1 device. It does not refresh the map, open a socket, send a status query, use MQTT as a fallback, or change the published layout. A positive result confirms only that Core reports a direct session at the time of the check; it does not verify a new reply on that session or qualify it for native writes.

**Test LAN RPC (v0.3.19, active but read-only):** In the same admin panel, choose **Test LAN RPC** to attempt one `get_status` request on the already-connected Roborock V1 LAN channel. The adapter checks for `python-roborock==7.26.1`, subscribes to that channel only, and requires a status reply with the matching RPC ID. It times out after 10 seconds without resending, reconnecting, switching to MQTT, refreshing the map, or changing the layout. Report the compact result as shown; no raw status values are displayed. A passing test verifies the status exchange only, not Divide firmware acceptance or final-reply handling.

The check is read-only and works with Preview only enabled. A geometric candidate is not evidence that the firmware accepts a write.

**Native Map Diagnostics (v0.3.21, read-only):** With the vacuum docked and the configured saved map active, open the admin **Room Editor → Native Map Diagnostics → Read Native Map Diagnostics**. This works independently of the draft editor and does not require a matching draft or a published layout. It reads the existing Home Assistant Roborock integration: it attempts one refresh of the active map and room table after Core discovery is complete, without selecting or switching floors. The result labels a confirmed refreshed snapshot, a confirmed cache only, or an explicit failure/timeout. There is no change to the vacuum's map or names, the saved draft, published layout, Area registry, or Divide receipt. No retry is automatic.

The report shows the current map flag, V1 index and grid frame, whether the saved draft and published fingerprints match, native segment IDs and Core-reported names, and the stored Divide outcome. A historical fingerprint mismatch cannot identify a specific old coordinate or map field that was never recorded. A name that is not reported does not prove a cleaning preset was deleted. If the published frame and binding/calibration match, the report also shows overlap with published Areas and details for up to eight of the smallest floor pieces per disconnected segment. This can help locate a small piece the robot assigned to a neighboring native segment; it does not verify or repair the split. **Check native sync** is still a separate, stricter published-layout preflight, now with status next to its button.

**Saved layout recovery preview (v0.3.22, read-only):** After reading Native Map Diagnostics, choose a source under **Saved layout recovery preview** to see the published layout or saved draft and its Home Assistant Area assignments. The preview uses the same map snapshot as the report, and displays a saved outline only when its coordinate frame and binding can be verified, even if the footprint fingerprint differs. Yellow marks current traversable floor with no saved outline, red marks floor covered by multiple saved outlines, and gray dashes mark saved outlines outside known traversable floor. The published view can highlight a native segment’s intersection with a saved Area in purple. That intersection is not confirmed native ownership. The preview is separate from the editable draft and does not restore, adopt, save, or publish anything.

**Coverage repair and draft save (v0.3.25):** After a fresh **Native Map Diagnostics** read, select the published layout under **Saved reference** and click **Preview coverage repair**. The proposal trims outlines to known floor and shades fills green. Single-neighbor gaps get a proposed room; for other gaps, use **Review gap** and **Preview room**. An isolated gap is marked **No adjacent room** and has no default; explicitly choose an existing room only if you recognize the highlighted patch. Unresolved gaps, overlaps, missing Areas, or rooms left with no floor prevent saving. With zero remaining coverage issues, click **Save repair as draft…** and confirm. This replaces the single saved draft slot if occupied; it does not merge with the old draft. The server re-reads the active map and checks that the reviewed floor, map binding, Area names, published layout and saved draft have not changed before rebuilding and saving the geometry. Another read of the same floor with a newer sequence is fine. If anything changed, re-run diagnostics and review the new preview. Publishing is a separate action with the same exact-coverage checks. The Roborock map, published layout and previous Divide receipt are unchanged by saving a repair draft. Live Divide is still disabled.

**Divide read-back review (v0.3.23, read-only):** In **Native Map Diagnostics**, check **Recorded Divide result** separately from the current map. A fresh read can show the current split and its alignment against the current published layout, not prove which operation created it. The v0.3.20 receipt has no saved pre-write geometry and remains unchanged. In the published recovery preview, select a **Native segment / Area overlap**. Cyan traces the selected native segment, and purple shows its intersection with the selected Area. Choices where a segment predominantly overlaps another Area are marked and listed first when the reference geometry supports that comparison. The area in px² is not a boundary offset or a native room assignment.

The disabled one-shot Divide path now reserves a bounded local pre-write geometry record before dispatch. Its read-back code checks map identity, frame and calibration independently of the footprint. On the same map with a different footprint it can compare the partition on common traversable floor, but it will not clear an unconfirmed result on that basis. It distinguishes two observed segments from a grid-verified boundary; an ambiguous read stays unconfirmed. This release does not resume or replay historical tests from storage.

**Previous one-time Divide hardware test (v0.3.20):** The test journaled its single direct-LAN attempt before sending; it did not resend or fall back to MQTT for the Divide. Terminal OK and actual map verification are separate. **Live Divide remains paused in both the editor and backend.** An unconfirmed result still blocks Space execution. Do not restore a map, rebuild the draft, republish the layout, or send another Divide just to obtain diagnostics.

## Space Cleaning and Home Assistant Assist (v0.3.0)

1. Use an existing published layout, or publish a new robot-seeded draft after assigning Areas as described above. A new publish records the calibration and current footprint for live Space Cleaning.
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

Commit both the source and generated files, then publish a GitHub Release tagged with the same version as `manifest.json` (`v0.3.25` for this release). This layout installs from the tagged source, with no separately attached installer ZIP. Use the public repository's release in Marketplace, not a personal or prototype archive. Keep updates user-initiated. On updates, follow any restart prompt, refresh the browser, and compare both build stamps. Test in preview before using live controls again. If you manually added an old Vacuum Manager JavaScript resource as a workaround, remove only that old resource so the bundled card can load; leave other resources, including Xiaomi, in place.

This project is intended as a first test release; device and browser behavior must be validated on the target HA installation. Removed or renamed devices may require readding the Vacuum Manager entry if their upstream registry identity changes; normal entity ID renames keep the stored registry identity. No connection to the vacuum or GitHub is needed to build the bundle. Home Assistant Marketplace does need access to GitHub to install or check updates; the vacuum does not.
