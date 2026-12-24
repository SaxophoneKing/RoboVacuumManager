# Vacuum Manager

Zone-first Home Assistant card for an existing Roborock integration. Vacuum Manager uses Home Assistant's device and entity registries; it does not pair with the vacuum, ask for credentials, connect to the Local Server separately, or send its own map polling requests. It works with whichever connection the existing Roborock integration uses, including a working local-server setup. This release binds one vacuum and one map per Home Assistant instance. Other brands, native room edits, and floor-surface detection are out of scope for this release.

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

## Room Editor preview (v0.2.0)

Open **Settings → Devices & services → Vacuum Manager → Configure → Open the admin Room Editor**. You can also open `/vacuum-manager-rooms` on your Home Assistant instance as an administrator. There is no editor link on the household card.

1. **Trace outline** once: click in sequence around the outer edge of the space you want to divide, then **Finish outline**. The editor freezes a copy of the configured image in your browser while editing. It does not auto-import robot room shapes. Do not trace an outdated map.
2. Select a region and choose **Divide**. Click near an edge, add bends inside if needed, then click near another edge. Endpoints snap to the selected boundary. Review the two pieces and choose which, if any, retains the original assignment. An unassigned piece can be named or assigned later. To correct a misplaced division, cut at the correct boundary and then **Merge** the extra piece into its neighbor. Merge requires a shared edge and one resulting outline without holes.
3. Assign an existing HA Area using the map selection or the color-coded list. Both have **New Room**. Actual HA Areas are created only when you publish a layout that uses them; Vacuum Manager does not add or move devices, create helper entities, or change Overview. HA decides whether an empty Area is displayed. Merging regions never deletes an Area. More than one region can point at the same Area.
4. Use **Undo edit** as needed, then **Review layout → Publish layout**. Reload the editor to verify the same colors, outlines, and assignments are back. An editor opened against an older stored revision cannot overwrite a newer save. A changed map binding, calibration, active-map identity, or image dimensions can require retracing; a visually changed map with the same metadata may still require manual retracing. Do not publish a draft over a replacement map without checking it.

This is an **editor-only milestone**. Layouts are saved locally in HA, not on the robot. No cleaning jobs, cleaning rectangles, native writes, surface-based suggestions, voice, or Room Cleanup controls are added yet. The household card remains Zone Cleanup first and works independently of room drafts. Verify the editor on your HA install before promoting this release.

## Release and update

This repository is distributed as a single integration with bundled JavaScript for the card and room editor under `custom_components/vacuum_manager/www/`. Keep both bundles and the build metadata in git. A trusted reviewer can regenerate and check them locally or in a Codespace:

```sh
python3 scripts/build.py
python3 scripts/build.py --check
python3 -m unittest discover -s tests
node --test tests/*.test.mjs
node --check custom_components/vacuum_manager/www/vacuum-manager-card.js
node --check custom_components/vacuum_manager/www/vacuum-manager-rooms.js
```

Commit both the source and generated files, then publish a GitHub Release tagged with the same version as `manifest.json` (`v0.2.0` for this release). This layout installs from the tagged source, with no separately attached installer ZIP. Use the public repository's release in Marketplace, not a personal or prototype archive. Keep updates user-initiated. On updates, follow any restart prompt, refresh the browser, and compare both build stamps. Test in preview before using live controls again. If you manually added an old Vacuum Manager JavaScript resource as a workaround, remove only that old resource so the bundled card can load; leave other resources, including Xiaomi, in place.

This project is intended as a first test release; device and browser behavior must be validated on the target HA installation. Removed or renamed devices may require readding the Vacuum Manager entry if their upstream registry identity changes; normal entity ID renames keep the stored registry identity. No connection to the vacuum or GitHub is needed to build the bundle. Home Assistant Marketplace does need access to GitHub to install or check updates; the vacuum does not.
