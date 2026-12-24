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

// Use the same padded envelope for edits and for the outline drawn by the card.
export const zoneEdgePadding = ({w,h}) => Math.min(24, Math.min(w,h)*0.10);
const MIN_SIDE = 50;

function overlapsImage(outline,{w,h}) {
  // SAT for the image rectangle and the reprojected robot rectangle. A touch
  // at an edge or a corner is not an overlap.
  const image=corners([0,0,w,h]);
  const axes=[{x:1,y:0},{x:0,y:1}];
  for(let i=0;i<2;i++){
    const a=outline[i], b=outline[i+1], length=Math.hypot(b.x-a.x,b.y-a.y);
    if(!length)return false;
    axes.push({x:(a.y-b.y)/length,y:(b.x-a.x)/length});
  }
  return axes.every(({x,y})=>{
    const p=outline.map(a=>a.x*x+a.y*y), q=image.map(a=>a.x*x+a.y*y);
    return Math.min(Math.max(...p),Math.max(...q))-Math.max(Math.min(...p),Math.min(...q))>1e-7;
  });
}

export function validZone(zone,toMap,size){
  if(!Array.isArray(zone)||zone.length!==4||zone.some(n=>!Number.isSafeInteger(n))||
    zone[2]-zone[0]<MIN_SIDE||zone[3]-zone[1]<MIN_SIDE)return false;
  const outline=corners(zone).map(toMap), pad=zoneEdgePadding(size);
  return outline.every(p=>Number.isFinite(p.x)&&Number.isFinite(p.y)&&
    p.x>=-pad&&p.y>=-pad&&p.x<=size.w+pad&&p.y<=size.h+pad)&&overlapsImage(outline,size);
}

export function zoneFromPixels(a,b, toRobot, toMap, size) {
  const ps = corners([a.x,a.y,b.x,b.y]).map(toRobot);
  const x=ps.map(p=>p.x), y=ps.map(p=>p.y);
  const zone=[Math.min(...x),Math.min(...y),Math.max(...x),Math.max(...y)].map(Math.round);
  if (!validZone(zone,toMap,size)) throw new Error('A zone must overlap the map and stay near its edge.');
  return zone;
}

export function addZoneInView(view,index,toRobot,toMap,size){
  const {x,y,w,h}=view;
  const offsets=[[0,0],[.10,.10],[-.10,-.10],[.10,-.10],[-.10,.10]];
  const [dx,dy]=offsets[index%offsets.length];
  const cx=x+w*(.5+dx), cy=y+h*(.5+dy);
  const halfW=w*.17, halfH=h*.17;
  return zoneFromPixels({x:cx-halfW,y:cy-halfH},{x:cx+halfW,y:cy+halfH},toRobot,toMap,size);
}

export function dragZone(base,delta,corner,toMap,size){
  if(!validZone(base,toMap,size)||!Number.isFinite(delta.x)||!Number.isFinite(delta.y))return base;
  const at=(ratio)=>{
    const dx=Math.round(delta.x*ratio),dy=Math.round(delta.y*ratio);
    const [x1,y1,x2,y2]=base;
    if(corner===null)return [x1+dx,y1+dy,x2+dx,y2+dy];
    // Keep the opposite corner fixed and prevent handles from flipping sides.
    return [corner===0||corner===3?Math.min(x2-MIN_SIDE,x1+dx):x1,
      corner===0||corner===1?Math.min(y2-MIN_SIDE,y1+dy):y1,
      corner===1||corner===2?Math.max(x1+MIN_SIDE,x2+dx):x2,
      corner===2||corner===3?Math.max(y1+MIN_SIDE,y2+dy):y2];
  };
  const target=at(1);
  if(validZone(target,toMap,size))return target;
  // Reaching the limit should feel like hitting an edge, not losing the box.
  let lo=0,hi=1,best=base;
  for(let i=0;i<24;i++){
    const mid=(lo+hi)/2, trial=at(mid);
    if(validZone(trial,toMap,size)){best=trial;lo=mid;}else hi=mid;
  }
  return best;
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
  if (state==='returning') return ['stop','return_to_base'];
  if (state==='docked') return ['play'];
  if (state==='idle') return ['play','return_to_base'];
  return ['return_to_base'];
}

export function transportAllowed(state,action){
  return action!=='play'&&!['unknown','unavailable',''].includes(state)&&
    !(action==='return_to_base'&&state==='returning')&&transportFor(state).includes(action);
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
