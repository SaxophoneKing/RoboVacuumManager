// Pure affine transform and zone encoding. Coordinates are in source image pixels
// and Roborock's native coordinate units, respectively.
export function affine(from, to) {
  if ([from, to].some(ps => !Array.isArray(ps) || ps.length !== 3 ||
      ps.some(p => !p || !Number.isFinite(p.x) || !Number.isFinite(p.y)))) {
    throw new Error('Three finite calibration pairs are required.');
  }
  const [a,b,c] = from, [p,q,r] = to;
  const ux=b.x-a.x, uy=b.y-a.y, vx=c.x-a.x, vy=c.y-a.y;
  const det=ux*vy-uy*vx;
  if (Math.abs(det) < 1e-6 * Math.max(1, Math.hypot(ux,uy)*Math.hypot(vx,vy))) {
    throw new Error('Calibration points are collinear or too close.');
  }
  return ({x,y}) => {
    const rx=x-a.x, ry=y-a.y;
    const s=(rx*vy-ry*vx)/det, t=(ux*ry-uy*rx)/det;
    return {x:p.x+s*(q.x-p.x)+t*(r.x-p.x), y:p.y+s*(q.y-p.y)+t*(r.y-p.y)};
  };
}

export const corners = ([x1,y1,x2,y2]) => [{x:x1,y:y1},{x:x2,y:y1},{x:x2,y:y2},{x:x1,y:y2}];

export function zoneFromPixels(a,b, toRobot, toMap, size) {
  const ps = corners([a.x,a.y,b.x,b.y]).map(toRobot);
  const x=ps.map(p=>p.x), y=ps.map(p=>p.y);
  const zone=[Math.min(...x),Math.min(...y),Math.max(...x),Math.max(...y)].map(Math.round);
  if (zone[2]-zone[0]<50 || zone[3]-zone[1]<50) throw new Error('Drag a larger cleaning zone.');
  const outline=corners(zone).map(toMap);
  if (outline.some(p=>!Number.isFinite(p.x)||!Number.isFinite(p.y)||p.x<0||p.y<0||p.x>size.w||p.y>size.h)) {
    throw new Error('The cleaning rectangle extends beyond the map image. Draw it farther from the edge.');
  }
  return zone;
}

export function zonePayload(zones,repeats) {
  if (!Number.isInteger(repeats)||repeats<1||repeats>3||!Array.isArray(zones)||!zones.length||zones.length>5) {
    throw new Error('Select one to five zones and one to three passes.');
  }
  if (zones.some(z=>!Array.isArray(z)||z.length!==4||z.some(n=>!Number.isSafeInteger(n))||z[2]<=z[0]||z[3]<=z[1])) {
    throw new Error('A selected zone is invalid.');
  }
  return {command:'app_zoned_clean',params:zones.map(z=>[...z,repeats])};
}

export function transportFor(state) {
  if (state==='cleaning') return ['pause','stop','return_to_base'];
  if (state==='paused') return ['resume','stop','return_to_base'];
  if (state==='returning') return ['stop'];
  if (state==='docked'||state==='idle') return ['play'];
  return [];
}

export function mapGuard({expectedSize, size, mapEntity, expectedMap, activeMap, singleMap}) {
  if (!Array.isArray(expectedSize)||expectedSize.length!==2||size.w!==expectedSize[0]||size.h!==expectedSize[1]) {
    return 'Map size is unconfirmed or changed. Verify calibration in preview mode.';
  }
  if (!mapEntity) return singleMap === true ? '' : 'Confirm single-map operation or configure an active-map entity.';
  if (!expectedMap || activeMap!==expectedMap) return 'The expected robot map is not confirmed as active.';
  return '';
}

export function chooseCalibration(reported, local) {
  for (const [points, source] of [[reported,'map metadata'],[local,'local settings']]) {
    if (!Array.isArray(points)||points.length!==3) continue;
    try {
      const map=points.map(p=>p.map), robot=points.map(p=>p.vacuum);
      return {source,toRobot:affine(map,robot),toMap:affine(robot,map)};
    } catch { /* No transform if the provider's metadata cannot be validated. */ }
  }
  return {source:'not available',toRobot:null,toMap:null};
}
