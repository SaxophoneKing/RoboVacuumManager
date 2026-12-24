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

// In the two-dimensional drag space, every affine map-edge and fixed-corner
// constraint is linear. Project onto the feasible region instead of backing
// off one shared ratio: the handle can slide along an edge it has reached.
function constrainDrag(base, toMap, size, mx, my, moving) {
  const pad=zoneEdgePadding(size), planes=[];
  const add=(x,y,limit)=>{
    const length=Math.hypot(x,y);
    if(length>1e-12)planes.push({x:x/length,y:y/length,limit:limit/length});
  };
  const rim=corners(base).map(toMap), image=corners([0,0,size.w,size.h]);
  const origin=toMap({x:0,y:0}), unitX=toMap({x:1,y:0}), unitY=toMap({x:0,y:1});
  const ux=unitX.x-origin.x, uy=unitX.y-origin.y;
  const vx=unitY.x-origin.x, vy=unitY.y-origin.y;
  for(const [i,p] of rim.entries()){
    const a=mx[i], b=my[i];
    add(a*ux,b*vx,size.w+pad-p.x); add(-a*ux,-b*vx,p.x+pad);
    add(a*uy,b*vy,size.h+pad-p.y); add(-a*uy,-b*vy,p.y+pad);
  }
  // A fixed opposite corner already overlaps the image for many resizes.
  // Retain actual polygon overlap in every case, including a box partly off
  // a rotated image corner. SAT extrema stay on the same corners while the
  // robot-axis rectangle keeps its orientation and positive side lengths.
  for(const [x,y] of [[1,0],[0,1],[-uy,ux],[-vy,vx]]){
    const length=Math.hypot(x,y), ax=x/length, ay=y/length;
    const dot=p=>p.x*ax+p.y*ay;
    const r=rim.map(dot), q=image.map(dot);
    const lo=r.indexOf(Math.min(...r)), hi=r.indexOf(Math.max(...r));
    const u=ux*ax+uy*ay, v=vx*ax+vy*ay;
    add(mx[lo]*u,my[lo]*v,Math.max(...q)-r[lo]-1e-7);
    add(-mx[hi]*u,-my[hi]*v,r[hi]-Math.min(...q)-1e-7);
  }
  if(!moving){
    const [x1,y1,x2,y2]=base;
    add(mx[0]-mx[1],0,x2-x1-MIN_SIDE);
    add(0,my[0]-my[2],y2-y1-MIN_SIDE);
  }
  return planes;
}

function nearestDragPoint(target,planes){
  const inside=(x,y)=>planes.every(p=>p.x*x+p.y*y<=p.limit+1e-6);
  if(inside(target.x,target.y))return target;
  let best=null, distance=Infinity;
  const consider=(x,y)=>{
    const d=Math.hypot(x-target.x,y-target.y);
    if(d<distance&&inside(x,y)){best={x,y};distance=d;}
  };
  // The closest point is on a single edge or at a vertex of the region.
  for(const [i,p] of planes.entries()){
    const d=p.x*target.x+p.y*target.y-p.limit;
    consider(target.x-d*p.x,target.y-d*p.y);
    for(let j=0;j<i;j++){
      const q=planes[j], det=p.x*q.y-p.y*q.x;
      if(Math.abs(det)>1e-10)consider((p.limit*q.y-p.y*q.limit)/det,(p.x*q.limit-p.limit*q.x)/det);
    }
  }
  return best;
}

export function prepareZoneDrag(base,corner,toMap,size){
  const moving=corner===null;
  const left=corner===0||corner===3, top=corner===0||corner===1;
  if((!moving&&(!Number.isInteger(corner)||corner<0||corner>3))||!validZone(base,toMap,size))return (_delta,last=base)=>last;
  const mx=moving?[1,1,1,1]:[+left,+!left,+!left,+left];
  const my=moving?[1,1,1,1]:[+top,+top,+!top,+!top];
  const [x1,y1,x2,y2]=base;
  const at=(x,y)=>[x1+mx[0]*x,y1+my[0]*y,x2+mx[1]*x,y2+my[2]*y];
  let planes;
  return (delta,last=base)=>{
    if(!Number.isFinite(delta.x)||!Number.isFinite(delta.y))return last;
    const dx=Math.round(delta.x), dy=Math.round(delta.y);
    const target=at(dx,dy);
    if(validZone(target,toMap,size))return target;
    planes??=constrainDrag(base,toMap,size,mx,my,moving);
    // A constraint may reduce requested motion, but must not turn an
    // outward resize into a shrink in order to gain more along the other axis.
    const minX=Math.min(0,dx), maxX=Math.max(0,dx), minY=Math.min(0,dy), maxY=Math.max(0,dy);
    const limited=[...planes,{x:1,y:0,limit:maxX},{x:-1,y:0,limit:-minX},
      {x:0,y:1,limit:maxY},{x:0,y:-1,limit:-minY}];
    const point=nearestDragPoint({x:dx,y:dy},limited);
    if(!point)return last;
    // The device takes integers. At a tight edge, rounding outward can
    // violate a constraint; use a nearby valid integer or keep the last draft.
    let best=last, distance=Infinity;
    for(let dx=-2;dx<=2;dx++)for(let dy=-2;dy<=2;dy++){
      const x=Math.round(point.x)+dx, y=Math.round(point.y)+dy;
      const d=Math.hypot(x-point.x,y-point.y);
      if(x<minX||x>maxX||y<minY||y>maxY)continue;
      const candidate=at(x,y);
      if(d<distance&&validZone(candidate,toMap,size)){best=candidate;distance=d;}
    }
    return best;
  };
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
