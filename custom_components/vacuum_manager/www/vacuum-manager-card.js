// Vacuum Manager 0.3.20 / build 42e2e9988accef6c2f2e
(() => {
// Pure affine transform and zone encoding. Coordinates are in source image pixels
// and Roborock's native coordinate units, respectively.
function affine(from, to) {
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

const corners = ([x1,y1,x2,y2]) => [{x:x1,y:y1},{x:x2,y:y1},{x:x2,y:y2},{x:x1,y:y2}];

// Use the same padded envelope for edits and for the outline drawn by the card.
const zoneEdgePadding = ({w,h}) => Math.min(24, Math.min(w,h)*0.10);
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

function validZone(zone,toMap,size){
  if(!Array.isArray(zone)||zone.length!==4||zone.some(n=>!Number.isSafeInteger(n))||
    zone[2]-zone[0]<MIN_SIDE||zone[3]-zone[1]<MIN_SIDE)return false;
  const outline=corners(zone).map(toMap), pad=zoneEdgePadding(size);
  return outline.every(p=>Number.isFinite(p.x)&&Number.isFinite(p.y)&&
    p.x>=-pad&&p.y>=-pad&&p.x<=size.w+pad&&p.y<=size.h+pad)&&overlapsImage(outline,size);
}

function zoneFromPixels(a,b, toRobot, toMap, size) {
  const ps = corners([a.x,a.y,b.x,b.y]).map(toRobot);
  const x=ps.map(p=>p.x), y=ps.map(p=>p.y);
  const zone=[Math.min(...x),Math.min(...y),Math.max(...x),Math.max(...y)].map(Math.round);
  if (!validZone(zone,toMap,size)) throw new Error('A zone must overlap the map and stay near its edge.');
  return zone;
}

function addZoneInView(view,index,toRobot,toMap,size){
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

function prepareZoneDrag(base,corner,toMap,size){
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

function zonePayload(zones,repeats) {
  if (!Number.isInteger(repeats)||repeats<1||repeats>3||!Array.isArray(zones)||!zones.length||zones.length>5) {
    throw new Error('Select one to five zones and one to three passes.');
  }
  if (zones.some(z=>!Array.isArray(z)||z.length!==4||z.some(n=>!Number.isSafeInteger(n))||z[2]<=z[0]||z[3]<=z[1])) {
    throw new Error('A selected zone is invalid.');
  }
  return {command:'app_zoned_clean',params:zones.map(z=>[...z,repeats])};
}

function transportFor(state) {
  if (state==='cleaning') return ['pause','stop','return_to_base'];
  if (state==='paused') return ['resume','stop','return_to_base'];
  if (state==='returning') return ['stop','return_to_base'];
  if (state==='docked') return ['play'];
  if (state==='idle') return ['play','return_to_base'];
  return ['return_to_base'];
}

function transportAllowed(state,action){
  return action!=='play'&&!['unknown','unavailable',''].includes(state)&&
    !(action==='return_to_base'&&state==='returning')&&transportFor(state).includes(action);
}

function mapGuard({expectedSize, size, mapEntity, expectedMap, activeMap, singleMap}) {
  if (!Array.isArray(expectedSize)||expectedSize.length!==2||size.w!==expectedSize[0]||size.h!==expectedSize[1]) {
    return 'Map size is unconfirmed or changed. Verify calibration in preview mode.';
  }
  if (!mapEntity) return singleMap === true ? '' : 'Confirm single-map operation or configure an active-map entity.';
  if (!expectedMap || activeMap!==expectedMap) return 'The expected robot map is not confirmed as active.';
  return '';
}

function chooseCalibration(reported, local) {
  for (const [points, source] of [[reported,'map metadata'],[local,'local settings']]) {
    if (!Array.isArray(points)||points.length!==3) continue;
    try {
      const map=points.map(p=>p.map), robot=points.map(p=>p.vacuum);
      return {source,toRobot:affine(map,robot),toMap:affine(robot,map)};
    } catch { /* No transform if the provider's metadata cannot be validated. */ }
  }
  return {source:'not available',toRobot:null,toMap:null};
}


const BUILD = Object.freeze({version:'0.3.20',id:'42e2e9988accef6c2f2e'});
const SPACE_MODES = [['vacuum','Vacuum'],['mop','Mop'],['clean','Vacuum + Mop']];
const ALLOWED = new Set(['idle','docked']);
const LABELS = {play:'Clean selected zones',pause:'Pause',resume:'Resume zone clean',stop:'Stop',return_to_base:'Return to dock',locate:'Locate',add:'Add Zone',undo:'Undo zone',clear:'Clear zones',pan:'Pan map',draw:'Draw zones'};
const ICONS = {play:'play',pause:'pause',resume:'play',stop:'stop',return_to_base:'home-map-marker',locate:'map-marker',add:'plus',undo:'undo',clear:'close',pan:'lock',draw:'lock-open-variant'};
const FIELDS = {cleaning_mode:'Cleaning mode',fan_speed:'Suction',mop_intensity:'Water',mop_route:'Mop route'};
const TILES = {main_brush:['Main brush left','brush'],side_brush:['Side brush left','brush-outline'],sensors:['Sensors left','radar'],filter:['Filter left','air-filter'],count:['Cleaning count','counter'],area:['Cleaned area','texture-box'],time:['Cleaning time','timer-outline']};
const svg = (name) => document.createElementNS('http://www.w3.org/2000/svg',name);
const available = (s) => s && !['unknown','unavailable',''].includes(s.state);

const style = `
  :host{display:block;--vm-accent:var(--primary-color,#03a9f4);--vm-border:var(--divider-color,#474747)}
  ha-card{overflow:hidden;color:var(--primary-text-color,#eee)}
  .map{position:relative;background:var(--card-background-color,#202020);margin:12px 12px 0}
  svg{display:block;width:100%;height:clamp(230px,70vw,405px);touch-action:none;user-select:none;cursor:default}
  svg.pan{cursor:grab} svg.editable [data-zone]{cursor:move}
  svg.editable [data-diagonal="nwse"]{cursor:nwse-resize}
  svg.editable [data-diagonal="nesw"]{cursor:nesw-resize}
  .zone-handle{pointer-events:all}
  .zone-label{pointer-events:none}
  .mapkeys{display:flex;gap:4px;position:absolute;bottom:5px;right:5px}
  .lock{position:absolute;top:4px;right:5px}
  .mapmessage{position:absolute;inset:35% 16px auto;text-align:center;pointer-events:none}
  button,select{background:var(--secondary-background-color,#282828);color:inherit;border:1px solid var(--vm-border);border-radius:8px;font:inherit;min-height:37px}
  button{cursor:pointer;padding:0 9px} button:disabled,select:disabled{opacity:.45;cursor:default}
  button:focus-visible,select:focus-visible,svg:focus-visible{outline:2px solid var(--vm-accent);outline-offset:2px}
  ha-icon{--mdc-icon-size:20px;vertical-align:middle}
  .cmd,.settings,.state,.status{padding:0 12px}
  .cmd{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin:10px 0 7px}
  .transport{display:grid;grid-template-columns:repeat(3,39px);gap:4px;align-items:center}
  .transport [data-action=play],.transport [data-action=pause],.transport [data-action=resume]{grid-column:1;grid-row:1}
  .transport [data-action=stop]{grid-column:2;grid-row:1}
  .transport [data-action=return_to_base]{grid-column:3;grid-row:1}
  .method{font-weight:550;white-space:nowrap;font-size:13px;margin-right:2px}
  .space-controls{display:flex;gap:6px;flex-wrap:wrap;padding:0 12px;margin:4px 0}
  .space-controls button[aria-pressed="true"]{border-color:var(--vm-accent);color:var(--vm-accent)}
  .space-controls button{min-height:34px}
  svg:not(.pan) [data-space]{cursor:pointer}
  .tools{display:flex;flex-wrap:wrap;gap:4px;margin-left:auto}
  .add-label{margin-left:3px;font-size:12px;white-space:nowrap}
  [data-action=play]:not(:disabled){border-color:var(--vm-accent);color:var(--vm-accent)}
  .settings{display:flex;flex-wrap:wrap;gap:6px 8px}
  label{display:flex;flex-direction:column;gap:2px;font-size:11px;color:var(--secondary-text-color,#bbb);flex:1;min-width:76px}
  select{max-width:100%;padding:2px 4px;font-size:12px;color:var(--primary-text-color,#eee)}
  .state{font-size:13px;line-height:1.4;margin-top:8px}
  .status{font-size:12px;line-height:1.35;overflow-wrap:anywhere;color:var(--secondary-text-color,#bbb);margin:3px 0 8px;min-height:15px}
  .status.error{color:var(--error-color,#f99)}
  .tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(104px,1fr));border-top:1px solid var(--vm-border);padding:7px 12px 5px;gap:6px 8px}
  .tile{min-width:0;display:flex;align-items:center;gap:5px;min-height:35px}
  .tile-label{font-size:10px;color:var(--secondary-text-color,#bbb)}
  .tile-value{font-size:13px;overflow-wrap:anywhere}
  details{border-top:1px solid var(--vm-border);padding:4px 12px 8px;font-size:11px;color:var(--secondary-text-color,#bbb)}
  summary{cursor:pointer}pre{white-space:pre-wrap;overflow-wrap:anywhere;margin:4px 0}
  [hidden]{display:none!important}
`;

class VacuumManagerCard extends HTMLElement {
  constructor(){
    super();
    this.attachShadow({mode:'open'});
    this._zones=[]; this._selectedZone=-1; this._overrides={}; this._zoom=1; this._panMode=false;
    this._preview=''; this._stateNotice=''; this._generation=0;
    this.shadowRoot.innerHTML=`<style>${style}</style><ha-card>
      <div class="map">
        <svg role="img" aria-label="Vacuum map. Use Add Zone, then drag the box or a corner." preserveAspectRatio="xMidYMid meet">
          <image x="0" y="0" preserveAspectRatio="none"></image><g class="selections"></g>
        </svg>
        <div class="mapmessage" role="status">Waiting for map</div>
        <button class="lock" type="button"></button>
        <div class="mapkeys"><button type="button" data-zoom="in" aria-label="Zoom in">+</button><button type="button" data-zoom="reset" aria-label="Reset zoom">×1</button><button type="button" data-zoom="out" aria-label="Zoom out">−</button></div>
      </div>
      <div class="cmd"><select class="method" aria-label="Cleanup method"><option value="zones">Zone Cleanup</option><option value="spaces">Spaces</option></select><div class="transport"></div><div class="tools"></div></div>
      <div class="space-controls" hidden><div class="space-buttons" role="group" aria-label="Published Spaces"></div>
        <button type="button" class="reload-spaces">Refresh Spaces</button><button type="button" class="preview-spaces">Preview plan</button>
      </div><div class="settings"></div>
      <div class="state"></div><div class="status" aria-live="polite"></div>
      <div class="tiles"></div>
      <details><summary>Build &amp; zone diagnostics</summary><pre class="diagnostic"></pre></details>
    </ha-card>`;
    this._map=this._q('svg'); this._image=this._q('svg image'); this._overlay=this._q('.selections');
    this._map.addEventListener('pointerdown',e=>this._pointerDown(e));
    this._map.addEventListener('pointermove',e=>this._pointerMove(e));
    this._map.addEventListener('pointerup',e=>this._pointerUp(e));
    for(const name of ['pointercancel','lostpointercapture']) this._map.addEventListener(name,e=>{
      if(this._gesture?.id===e.pointerId){this._gesture=null;this._render();}
    });
    this.shadowRoot.querySelectorAll('[data-zoom]').forEach(b=>b.onclick=()=>this._changeZoom(b.dataset.zoom));
    this._q('.lock').onclick=()=>{this._gesture=null;this._panMode=!this._panMode;this._render();};
    this._q('.transport').onclick=e=>this._buttonClick(e);
    this._q('.tools').onclick=e=>this._buttonClick(e);
    this._q('.method').onchange=e=>this._changeMethod(e.target.value);
    this._q('.reload-spaces').onclick=()=>void this._loadSpaces();
    this._q('.preview-spaces').onclick=()=>void this._cleanSpaces(true);
    this._q('.space-buttons').onclick=e=>{const id=e.target.closest('button')?.dataset.space;if(id)this._toggleSpace(id);};
  }
  _q(s){return this.shadowRoot.querySelector(s);}
  static getStubConfig(){return {};}
  getCardSize(){return 8;}
  setConfig(config){
    this._config=config; this._zones=[]; this._selectedZone=-1; this._gesture=null; this._overrides={}; this._profile=-1; this._repeats=1;
    this._preview=''; this._stateNotice=''; this._ownedZone=false;this._resumeCommand=null;
    this._spaceData=null;this._spaceError='';this._spaceMode='vacuum';this._spacePasses=1;this._spacePicked=new Set();this._method='zones';this._q('.method').value='zones';
    this._render();
  }
  connectedCallback(){this._loadInfo();}
  disconnectedCallback(){
    clearTimeout(this._infoRetry);this._infoRetry=null;
  }
  set hass(value){this._hass=value;this._loadInfo();this._render();}
  _loadInfo(){
    if (!this.isConnected || !this._hass?.callWS || this._info || this._loading || this._infoRetry) return;
    this._loading=true;
    this._hass.callWS({type:'vacuum_manager/info'}).then(info=>{
      this._info=info;this._infoError='';this._render();if(this._method==='spaces')void this._loadSpaces();
    }).catch(err=>{
      this._infoError=err.message || 'Vacuum Manager is not ready.';
      if(this.isConnected)this._infoRetry=setTimeout(()=>{this._infoRetry=null;this._loadInfo();},5000);
      this._render();
    }).finally(()=>{this._loading=false;});
  }
  get _dry(){return this._info?.settings?.preview_only!==false || this._info?.can_control!==true || this._config?.dry_run===true;}
  get _vac(){return this._hass?.states?.[this._info?.entity];}
  get _entity(){return this._info?.entity;}
  _source(key){return this._info?.entities?.[key];}
  _state(key){return this._hass?.states?.[this._source(key)];}
  _mapState(){return this._hass?.states?.[this._info?.map_entity];}
  _syncCalibration(){
    const map=this._mapState();
    const reported=available(map)?map.attributes?.calibration_points:null;
    const local=this._info?.settings?.calibration;
    const key=JSON.stringify([this._info?.map_entity,reported,local]);
    if(key===this._calKey)return;
    this._calKey=key;
    const fit=chooseCalibration(reported,local);
    this._toRobot=fit.toRobot;this._toMap=fit.toMap;this._calSource=fit.source;
    this._zones=[];this._gesture=null;this._preview='';
  }
  _syncImage(){
    const state=this._mapState();
    const path=state?.attributes?.entity_picture;
    if (!available(state)||typeof path!=='string'||!path.startsWith('/api/image_proxy/')) {
      this._imageError='Waiting for the Home Assistant map image.';
      this._imageKey=null; this._generation++;
      return;
    }
    const stamp=state.last_changed || state.state;
    const url=new URL(path,window.location.origin);
    if(url.origin!==window.location.origin){this._imageError='Map source must use this Home Assistant host.';return;}
    const key=`${path}|${stamp}`;
    if (key===this._imageKey) return;
    this._imageKey=key;
    url.searchParams.set('vm_map',stamp);
    const generation=++this._generation, img=new Image();
    img.onload=()=>{
      if(generation!==this._generation)return;
      const next={w:img.naturalWidth,h:img.naturalHeight};
      if(!next.w||!next.h){this._imageError='Map image is empty.';this._render();return;}
      const changed=!this._size || this._size.w!==next.w || this._size.h!==next.h;
      this._size=next; this._imageError='';
      this._image.setAttribute('href',url.pathname+url.search);
      this._image.setAttribute('width',next.w);this._image.setAttribute('height',next.h);
      if(changed){this._zones=[];this._gesture=null;this._preview='';this._resetView();}
      this._render();
    };
    img.onerror=()=>{if(generation===this._generation){this._imageError='Map image could not be loaded.';this._render();}};
    img.src=url.href;
  }
  _resetView(){if(!this._size)return;this._zoom=1;this._view={x:0,y:0,...this._size};this._setView();}
  _setView(){
    const v=this._view;
    if(!v)return;
    // A gutter makes an overhanging edge/handle visible without changing pan limits.
    const pad=(zoneEdgePadding(this._size)+Math.min(this._size.w,this._size.h)*.045)/this._zoom;
    this._map.setAttribute('viewBox',`${v.x-pad} ${v.y-pad} ${v.w+2*pad} ${v.h+2*pad}`);
  }
  _changeZoom(op){
    if(!this._size)return;
    this._gesture=null;
    if(op==='reset'){this._resetView();this._render();return;}
    const zoom=Math.max(1,Math.min(4,this._zoom*(op==='in'?1.35:1/1.35)));
    const {x,y,w,h}=this._view;
    const nw=this._size.w/zoom, nh=this._size.h/zoom;
    this._zoom=zoom;this._view={x:x+(w-nw)/2,y:y+(h-nh)/2,w:nw,h:nh};
    this._boundView();this._setView();this._render();
  }
  _boundView(){
    const v=this._view;
    v.x=Math.min(Math.max(0,v.x),this._size.w-v.w);
    v.y=Math.min(Math.max(0,v.y),this._size.h-v.h);
  }
  _point(e,inverse){
    if(!inverse)return null;
    const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(inverse);
    return Number.isFinite(p.x)&&Number.isFinite(p.y)?p:null;
  }
  _canEditZones(){
    return !!(this._size&&this._toRobot&&this._toMap&&this._ready()&&!this._imageError&&
      !this._busy&&!this._expect&&ALLOWED.has(this._vac?.state));
  }
  _addZone(){
    if(!this._canEditZones()||this._gesture||this._zones.length>=5)return;
    try{
      this._zones.push(addZoneInView(this._view,this._zones.length,this._toRobot,this._toMap,this._size));
      this._selectedZone=this._zones.length-1;this._panMode=false;this._preview='';this._say('');
    }catch(err){this._say(err.message,true);}
    this._render();
  }
  _changeMethod(value){
    this._method=value;this._gesture=null;this._overlayKey=null;this._preview='';this._say('');
    if(value==='spaces')void this._loadSpaces();
    this._render();
  }
  async _loadSpaces(){
    if(!this._ready()||this._spaceLoading||this._busy)return;
    this._spaceLoading=true;this._spaceError='';this._render();
    try{
      const next=await this._hass.callWS({type:'vacuum_manager/spaces/list'});
      if(this._spaceData?.revision!==next.revision)this._spacePicked.clear();
      const ids=new Set(next.spaces.map(s=>s.id));
      this._spacePicked=new Set([...this._spacePicked].filter(id=>ids.has(id)));
      this._spaceData=next;this._say('');
    }catch(err){this._spaceData=null;this._spacePicked.clear();this._spaceError=err.message||'Published Spaces are unavailable.';}
    finally{this._overlayKey=null;this._spaceLoading=false;this._render();}
  }
  _toggleSpace(id){
    if(this._busy||this._expect||!this._spaceData?.spaces?.some(s=>s.id===id))return;
    if(this._spacePicked.has(id))this._spacePicked.delete(id);else this._spacePicked.add(id);
    this._say('');this._preview='';this._render();
  }
  _spaceFrameOK(){return Boolean(this._size&&this._spaceData?.size?.[0]===this._size.w&&this._spaceData?.size?.[1]===this._size.h);}
  _drawSpaces(){
    if(!this._spaceFrameOK()){
      this._overlay.replaceChildren();this._overlayKey=null;return;
    }
    const key=`spaces:${this._spaceData.revision}:${this._spaceData.size}:${[...this._spacePicked].join(',')}`;
    if(this._overlayKey===key)return;
    this._overlayKey=key;
    this._overlay.replaceChildren(...this._spaceData.spaces.map(space=>{
      const path=svg('path'), selected=this._spacePicked.has(space.id);
      path.dataset.space=space.id;
      const d=space.polygons.map(p=>p.map(r=>`M${r.map(({x,y})=>`${x},${y}`).join(' L')} Z`).join(' ')).join(' ');
      for(const [k,v] of Object.entries({d,'fill-rule':'evenodd',fill:selected?'#30b8ff85':'#30b8ff25',
        stroke:selected?'#def5ff':'#51c7ff','stroke-width':selected?'2.5':'1','vector-effect':'non-scaling-stroke'}))path.setAttribute(k,v);
      const title=svg('title');title.textContent=space.name;path.append(title);return path;
    }));
  }
  _renderSpaceMenus(disabled){
    const node=this._q('.space-controls');node.hidden=this._method!=='spaces';
    this._q('.method').disabled=!!this._busy;
    if(node.hidden)return;
    const buttons=this._q('.space-buttons');
    const spaces=this._spaceData?.spaces||[];
    const key=JSON.stringify([spaces.map(s=>[s.id,s.name]), [...this._spacePicked],disabled]);
    if(buttons._key!==key){
      const focus=this.shadowRoot.activeElement?.dataset?.space;
      buttons._key=key;buttons.replaceChildren(...spaces.map(s=>{
        const button=document.createElement('button');button.type='button';button.dataset.space=s.id;
        button.textContent=s.name;button.disabled=disabled;
        button.setAttribute('aria-pressed',String(this._spacePicked.has(s.id)));return button;
      }));
      if(focus)Array.from(buttons.children).find(b=>b.dataset.space===focus)?.focus();
    }
    this._q('.reload-spaces').disabled=!!(this._busy||this._spaceLoading||!this._ready());
    this._q('.preview-spaces').disabled=!this._spaceFrameOK()||!this._spacePicked.size||!!(this._busy||this._spaceLoading||this._expect)||!this._ready();
  }
  _pointerDown(e){
    if(!this._size||this._imageError||this._gesture||e.button!==0||!e.isPrimary)return;
    const matrix=this._map.getScreenCTM();if(!matrix)return;
    const inverse=matrix.inverse(), p=this._point(e,inverse);if(!p)return;
    if(this._panMode){
      if(p.x<0||p.y<0||p.x>this._size.w||p.y>this._size.h)return;
      this._gesture={id:e.pointerId,pan:true,base:{...this._view},scale:matrix.a,sx:e.clientX,sy:e.clientY};
    }else{
      if(this._method==='spaces'){const id=e.target.closest('[data-space]')?.dataset.space;if(id)this._toggleSpace(id);return;}
      const hit=e.target.closest('[data-zone]');
      if(!hit||!this._canEditZones())return;
      const index=Number(hit.dataset.zone), base=this._zones[index];
      if(!base)return;
      const corner=hit.dataset.corner===undefined?null:Number(hit.dataset.corner);
      const toRobot=this._toRobot;
      this._selectedZone=index;
      // Freeze the mapping and the pointer's original offset for this gesture.
      this._gesture={id:e.pointerId,index,base,draft:base,inverse,toRobot,
        anchor:toRobot(p), scale:Math.hypot(matrix.a,matrix.b||0)||1, fit:prepareZoneDrag(base,corner,this._toMap,this._size)};
    }
    e.preventDefault();this._map.setPointerCapture(e.pointerId);this._render();
  }
  _pointerMove(e){
    const g=this._gesture;if(!g||g.id!==e.pointerId)return;
    if(g.pan){
      this._view={...g.base,x:g.base.x-(e.clientX-g.sx)/g.scale,y:g.base.y-(e.clientY-g.sy)/g.scale};
      this._boundView();this._setView();this._draw();
    }else if(this._canEditZones()&&this._zones[g.index]===g.base){
      const p=this._point(e,g.inverse);if(!p)return;
      const robot=g.toRobot(p), next=g.fit({x:robot.x-g.anchor.x,y:robot.y-g.anchor.y},g.draft);
      if(next.some((value,i)=>value!==g.draft[i])){g.draft=next;this._draw();}
    }
  }
  _pointerUp(e){
    const g=this._gesture;if(!g||g.id!==e.pointerId)return;
    this._gesture=null;
    if(!g.pan&&this._canEditZones()&&this._zones[g.index]===g.base){
      // Release events can carry a different point. Commit the outline last drawn.
      const zone=g.draft;
      if(zone.some((value,i)=>value!==g.base[i])){this._zones[g.index]=zone;this._preview='';this._say('');}
    }
    this._render();
  }
  _draw(){
    if(this._method==='spaces'){this._drawSpaces();return;}
    if(!this._size||!this._toMap){
      this._overlay.replaceChildren();this._overlayKey=null;return;
    }
    const editing=!this._panMode&&this._canEditZones();
    const selected=this._zones[this._selectedZone]?this._selectedZone:this._zones.length-1;
    const key=`${this._zones.length}:${selected}:${editing}:${this._size.w}`;
    if(this._overlayKey!==key){
      // Keep shapes and hit targets mounted throughout a drag or state update.
      this._overlayKey=key;
      const shapes=[], labels=[], handles=[];
      this._zoneViews=this._zones.map((_,i)=>{
        const shape=svg('polygon'), label=svg('text'), controls=[];
        shape.setAttribute('fill',i===selected?'#40b6ff66':'#40b6ff40');
        shape.setAttribute('stroke','#51c7ff');shape.setAttribute('stroke-width',i===selected?'2.5':'1.5');shape.setAttribute('vector-effect','non-scaling-stroke');
        shape.dataset.zone=String(i);shapes.push(shape);
        for(const [k,v] of Object.entries({class:'zone-label','text-anchor':'middle','dominant-baseline':'central',fill:'white',stroke:'#123','paint-order':'stroke fill','font-size':Math.max(9,this._size.w/40)}))label.setAttribute(k,v);
        label.textContent=String(i+1);labels.push(label);
        if(editing&&i===selected)for(let corner=0;corner<4;corner++){
          const handle=svg('circle'), dot=svg('circle');
          handle.dataset.zone=String(i);handle.dataset.corner=String(corner);
          handle.setAttribute('class','zone-handle');handle.setAttribute('fill','transparent');
          for(const [k,v] of Object.entries({fill:'#e5f8ff',stroke:'#126386','stroke-width':1.5,'pointer-events':'none','vector-effect':'non-scaling-stroke'}))dot.setAttribute(k,v);
          controls.push({handle,dot});handles.push(handle,dot);
        }
        return {shape,label,controls};
      });
      this._overlay.replaceChildren();this._overlay.append(...shapes,...labels,...handles);
    }
    const g=this._gesture;
    const matrix=g&&!g.pan?null:this._map.getScreenCTM();
    const scale=(g&&!g.pan&&g.scale)||Math.hypot(matrix?.a||0,matrix?.b||0)||1;
    for(const [i,z] of this._zones.entries()){
      const {shape,label,controls}=this._zoneViews[i];
      const ps=corners(g&&!g.pan&&g.index===i&&editing&&g.base===z?g.draft:z).map(this._toMap);
      shape.setAttribute('points',ps.map(p=>`${p.x},${p.y}`).join(' '));
      label.setAttribute('x',ps.reduce((n,p)=>n+p.x,0)/4);label.setAttribute('y',ps.reduce((n,p)=>n+p.y,0)/4);
      if(controls.length){
        const spacing=Math.min(...ps.map((p,j)=>Math.hypot(p.x-ps[(j+1)%4].x,p.y-ps[(j+1)%4].y)));
        const radius=Math.min(13/scale,spacing/4);
        for(const [corner,{handle,dot}] of controls.entries()){
          const p=ps[corner], opposite=ps[(corner+2)%4];
          handle.dataset.diagonal=(opposite.x-p.x)*(opposite.y-p.y)>=0?'nwse':'nesw';
          handle.setAttribute('cx',p.x);handle.setAttribute('cy',p.y);handle.setAttribute('r',radius);
          dot.setAttribute('cx',p.x);dot.setAttribute('cy',p.y);dot.setAttribute('r',Math.min(5.5/scale,radius));
        }
      }
    }
  }
  _guard(){
    if(!this._ready()) return 'Card and integration builds do not match.';
    if(!this._size||this._imageError)return 'The current map image is unavailable.';
    if(!this._toRobot)return 'Map calibration is required.';
    if(this._info.active_map_unreadable)return 'The active map is not readable.';
    const settings=this._info.settings||{};
    return mapGuard({expectedSize:settings.expected_size,size:this._size,mapEntity:this._source('active_map'),expectedMap:settings.expected_map,activeMap:this._state('active_map')?.state,singleMap:settings.single_map===true&&this._info.map_count===1});
  }
  _ready(){return this._hass?.connected!==false && this._info?.version===BUILD.version && this._info?.build_id===BUILD.id;}
  _say(message,error=false){this._stateNotice=message;this._noticeError=error;}
  _listFor(key){
    if(key==='fan_speed'){const speeds=this._vac?.attributes?.fan_speed_list;return Array.isArray(speeds)?speeds:[];}
    const s=this._state(key);
    return available(s)&&Array.isArray(s.attributes?.options)?s.attributes.options:[];
  }
  _makeSetting(key,title,items,current,onChange,disabled=false){
    const label=document.createElement('label'), select=document.createElement('select');
    label.textContent=title;
    for(const [value,text] of items){const option=document.createElement('option');option.value=value;option.textContent=text;select.append(option);}
    select.value=String(current);select.disabled=disabled;
    select.onchange=()=>{onChange(select.value);this._preview='';this._render();};
    label.append(select);return label;
  }
  _renderSettings(){
    const node=this._q('.settings');
    if(this._method==='spaces'){
      const disabled=!!(this._busy||this._expect||this._spaceLoading);
      const modes=this._spaceData?.modes||[];
      const opts=SPACE_MODES.map(([key,label])=>[key,modes.includes(key)?label:`${label} (not verified)`]);
      const id=JSON.stringify(['spaces',opts,this._spaceMode,this._spacePasses,disabled]);
      if(id!==this._settingsKey){
        this._settingsKey=id;node.replaceChildren(
          this._makeSetting('space_mode','Cleaning mode',opts,this._spaceMode,v=>{this._spaceMode=v;},disabled),
          this._makeSetting('space_passes','Passes',[[1,'1×'],[2,'2×'],[3,'3×']],this._spacePasses,v=>{this._spacePasses=Number(v);},disabled));
      }
      return;
    }
    const disabled=!!(this._busy||this._expect||!ALLOWED.has(this._vac?.state));
    const specs=Object.entries(FIELDS).map(([key,label])=>[key,label,this._listFor(key),key==='fan_speed'?this._vac?.attributes?.fan_speed:this._state(key)?.state]);
    const profiles=Array.isArray(this._config.profiles)?this._config.profiles:[];
    const id=JSON.stringify([disabled,specs,this._profile,this._overrides,this._repeats,profiles]);
    if(id===this._settingsKey)return;this._settingsKey=id;
    const frag=document.createDocumentFragment();
    frag.append(this._makeSetting('profile','Profile',[[-1,'Current settings'],...profiles.map((p,i)=>[i,String(p.name||`Profile ${i+1}`)])],this._profile,v=>{
      this._profile=Number(v);this._overrides={};
      const p=profiles[this._profile];
      if(p)for(const key of Object.keys(FIELDS))if(typeof p[key]==='string')this._overrides[key]=p[key];
      this._repeats=p?.repeats??1;
    },disabled));
    for(const [key,label,values,device] of specs){
      if(!values.length)continue;
      const current=this._overrides[key]??'';
      const opts=[['',device?`${device} (current)`:'Use current'],...values.map(v=>[v,v])];
      if(current&&!values.includes(current))opts.push([current,`${current} (unavailable)`]);
      frag.append(this._makeSetting(key,label,opts,current,v=>{if(v)this._overrides[key]=v;else delete this._overrides[key];},disabled));
    }
    frag.append(this._makeSetting('passes','Passes',[[1,'1×'],[2,'2×'],[3,'3×']],this._repeats,v=>this._repeats=Number(v),disabled));
    node.replaceChildren(frag);
  }
  _renderButtons(node,entries){
    const key=JSON.stringify(entries);if(node._key===key)return;node._key=key;
    node.replaceChildren(...entries.map(([action,disabled,label])=>{
      const b=document.createElement('button');b.type='button';b.dataset.action=action;b.disabled=disabled;
      this._decorate(b,action,label);return b;
    }));
  }
  _decorate(b,action,label){
    const title=label||LABELS[action];b.title=title;b.setAttribute('aria-label',title);
    const icon=document.createElement('ha-icon');icon.setAttribute('icon',`mdi:${ICONS[action]}`);b.replaceChildren(icon);
    if(action==='add'){
      const text=document.createElement('span');text.className='add-label';text.textContent='Add Zone';b.append(text);
    }
  }
  _show(node,text){if(node.textContent!==text)node.textContent=text;}
  _render(){
    if(!this._config)return;
    this._syncCalibration();
    this._syncImage();
    const state=this._vac?.state||'unavailable';
    if(this._expect&&state!==this._expect.initial){
      this._expect=null; clearTimeout(this._confirmTimer);
      this._say(`Home Assistant reports: ${state}.`);
    }
    if(this._lastState!==state && ['idle','docked','returning','unavailable','unknown','error'].includes(state) && !this._busy){this._ownedZone=false;this._resumeCommand=null;}
    this._lastState=state;
    const previous=this._activeMap, active=this._state('active_map')?.state;
    this._activeMap=active;
    if(previous!==undefined&&previous!==active){
      this._zones=[];this._gesture=null;this._preview='';this._spaceData=null;this._spacePicked?.clear();
      if(this._method==='spaces')void this._loadSpaces();
    }
    const error=this._infoError||this._imageError||(!this._size?'Waiting for map':'');
    const mapMessage=this._q('.mapmessage'); this._show(mapMessage,error);mapMessage.hidden=!error;
    const lock=this._q('.lock');
    if(lock._mode!==this._panMode){lock._mode=this._panMode;this._decorate(lock,this._panMode?'draw':'pan',this._panMode?'Switch to map selection':'Unlock map for panning');lock.setAttribute('aria-pressed',String(this._panMode));}
    this._map.classList.toggle('pan',this._panMode);
    const spaces=this._method==='spaces';
    this._map.setAttribute('aria-label',spaces?'Vacuum map. Select published Spaces from the map or name buttons.':'Vacuum map. Use Add Zone, then drag the box or a corner.');
    this._map.classList.toggle('editable',!spaces&&!this._panMode&&this._canEditZones());
    const transport=transportFor(state);
    const targetReady=spaces?this._spaceFrameOK()&&this._spacePicked.size>0&&!this._spaceLoading&&
      this._spaceData?.native_sync!=='unconfirmed'&&(this._dry||this._spaceData?.modes?.includes(this._spaceMode)):
      this._toRobot&&this._zones.length>0&&(this._dry||!this._guard());
    const playDisabled=!ALLOWED.has(state)||!targetReady||!!this._gesture||!this._ready()||!!this._expect||!!this._imageError;
    this._renderButtons(this._q('.transport'),transport.map(action=>[action,
      !!this._busy || (action==='play'?playDisabled:
        this._dry||!this._ready()||!transportAllowed(state,action)||(action==='resume'&&(!this._ownedZone||!!this._guard()))),
      action==='play'?(spaces?(this._dry?'Preview selected Spaces':'Clean selected Spaces'):(this._dry?'Preview zone command':undefined)):
        action==='resume'&&this._resumeCommand==='resume_segment_clean'?'Resume Space cleaning':undefined]));
    this._renderButtons(this._q('.tools'),[['add',!this._canEditZones()||this._zones.length>=5],['locate',this._dry||!available(this._vac)||!this._ready()||!!this._busy],['undo',!this._zones.length||!!this._busy],['clear',!this._zones.length||!!this._busy]]);
    this._q('.tools').hidden=spaces;this._renderSpaceMenus(!!(this._busy||this._expect||this._spaceLoading));
    this._renderSettings();
    const battery=this._state('battery');
    const pct=available(battery)?battery.state:this._vac?.attributes?.battery_level;
    const progress=this._state('progress');
    const stateLabel=state[0].toUpperCase()+state.slice(1);
    this._show(this._q('.state'),`${stateLabel}${pct!=null?` · ${pct}%`:''}${state==='cleaning'&&available(progress)?` · ${progress.state}% cleaned`:''} · ${spaces?`${this._spacePicked.size} selected`:`${this._zones.length} zone${this._zones.length===1?'':'s'}`}${this._dry?' · Preview only':''}`);
    const status=this._q('.status'); const guard=!spaces&&!this._dry&&this._ready()?this._guard():'';
    this._show(status,this._stateNotice||this._infoError||(this._info&&!this._ready()?'Version mismatch. Reload the matching card.':guard)||(spaces?(this._spaceError||(this._spaceLoading?'Loading published Spaces…':this._spaceData?.native_sync==='unconfirmed'?'Robot map edit unconfirmed. Review it in Vacuum Manager Settings.':'Select one or more Spaces.')):(!this._toRobot?'Map view only. Add calibration in Vacuum Manager settings.':this._panMode?'Drag to pan. Lock the map to edit zones.':this._zones.length?'Drag a zone to move it or a corner to resize.':'Press Add Zone to place a cleaning box.')));
    status.classList.toggle('error',!!(this._noticeError||guard||this._infoError||spaces&&this._spaceError||this._info&&!this._ready()));
    this._renderTiles();
    const hash=c=>c?.slice(0,12)||'—';
    const pairs=this._zones.map(z=>`[${z.join(', ')}]`).join('  ');
    this._show(this._q('.diagnostic'),`Card v${BUILD.version} · ${hash(BUILD.id)}\nBackend ${this._info?`v${this._info.version} · ${hash(this._info.build_id)}`:'—'}\nVacuum: ${this._info?.device?.name||this._vac?.attributes?.friendly_name||'—'}\nModel: ${this._info?.device?.model||'—'}\nCalibration: ${this._calSource||'—'}\nImage: ${this._size?`${this._size.w} × ${this._size.h} px`:'—'}\nActive map: ${active??'not detected'}\nMap updated: ${this._mapState()?.last_changed||'—'}\n${pairs?`Zone coordinates: ${pairs}\n`:''}${this._preview}`);
    this._draw();
  }
  _renderTiles(){
    const data=[['Fan speed','fan',this._vac?.attributes?.fan_speed??'—']];
    for(const [key,[title,icon]] of Object.entries(TILES)){
      const s=this._state(key), unit=s?.attributes?.unit_of_measurement;
      let value=available(s)?`${s.state}${unit?` ${unit}`:''}`:'—';
      if(available(s)&&['main_brush','side_brush','filter','sensors'].includes(key)&&unit==='s'&&Number.isFinite(Number(s.state)))value=`${Math.round(Number(s.state)/360)/10} h`;
      data.push([title,icon,value]);
    }
    const stamp=JSON.stringify(data);if(stamp===this._tileKey)return;this._tileKey=stamp;
    this._q('.tiles').replaceChildren(...data.map(([title,icon,value])=>{
      const d=document.createElement('div');d.className='tile';
      const ico=document.createElement('ha-icon');ico.setAttribute('icon',`mdi:${icon}`);
      const text=document.createElement('div'), label=document.createElement('div'), val=document.createElement('div');
      label.className='tile-label';label.textContent=title;val.className='tile-value';val.textContent=value;
      text.append(label,val);d.append(ico,text);return d;
    }));
  }
  _buttonClick(e){
    const b=e.target.closest('button');if(!b||b.disabled)return;
    const a=b.dataset.action;
    if(a==='add'){this._addZone();return;}
    if(a==='undo'||a==='clear'){
      this._gesture=null;
      if(a==='undo')this._zones.pop();else this._zones=[];
      this._preview='';this._say('');this._render();return;
    }
    if(a==='play'){if(this._method==='spaces')void this._cleanSpaces(this._dry);else void this._clean();}
    else void this._transport(a);
  }
  async _call(domain,service,data={},target=this._entity){
    if(!target||!this._hass.services?.[domain]?.[service])throw new Error(`${domain}.${service} is not available.`);
    // HA frontend callService uses the current user's ordinary entity permissions.
    return this._hass.callService(domain,service,data,{entity_id:target});
  }
  _settingsPlan(){
    const plan=[];
    for(const key of Object.keys(FIELDS)){
      const option=this._overrides[key];if(!option)continue;
      if(!this._listFor(key).includes(option))throw new Error(`${FIELDS[key]} option “${option}” isn't available.`);
      if(key==='fan_speed')plan.push(['vacuum','set_fan_speed',{fan_speed:option},this._entity]);
      else plan.push(['select','select_option',{option},this._source(key)]);
    }
    return plan;
  }
  _waitState(initial){
    if(this._vac?.state!==initial){this._say(`Home Assistant reports: ${this._vac?.state}.`);return;}
    this._expect={initial};this._say('Command accepted by Home Assistant. Waiting for robot status…');
    clearTimeout(this._confirmTimer);
    this._confirmTimer=setTimeout(()=>{
      this._expect=null;
      this._say('No state change confirmed yet. Check the robot before retrying.',true);this._render();
    },45000);
  }
  async _readBackForWrite(){
    // Recheck local binding, options and current user's rights before using any HA action.
    const prior=this._info;
    const fresh=await this._hass.callWS({type:'vacuum_manager/info'});
    this._info=fresh;
    const same=['entity','map_entity','map_count','active_map_unreadable','entities','settings'].every(key=>
      JSON.stringify(prior?.[key])===JSON.stringify(fresh?.[key]));
    if(!same||!this._ready()||this._dry){
      this._zones=[];this._preview='';this._ownedZone=false;this._resumeCommand=null;
      throw new Error('Vacuum settings, access, or map changed. No command was sent. Review and try again.');
    }
  }
  async _cleanSpaces(preview){
    if(this._busy||this._gesture||this._expect||this._spaceLoading||!this._ready()||this._imageError||
      !this._spaceFrameOK()||!this._spacePicked.size||(!preview&&!ALLOWED.has(this._vac?.state)))return;
    const state=this._vac?.state;
    this._busy=true;this._render();
    try{
      const result=await this._hass.callWS({type:'vacuum_manager/spaces/run',spaces:[...this._spacePicked],
        mode:this._spaceMode,passes:this._spacePasses,revision:this._spaceData.revision,dry_run:preview||this._dry});
      if(result.dry_run){
        const route=result.route==='native_segments'?'native robot segments':'Home Assistant zones';
        this._preview=JSON.stringify(result,null,2);this._q('details').open=true;
        this._say(`Preview: ${result.spaces.join(', ')} via ${route}. No cleaning sent.${result.mode_available?'':' Mode not verified for a live run.'}`);
      }else{
        this._ownedZone=true;
        this._resumeCommand=result.route==='native_segments'?'resume_segment_clean':'resume_zoned_clean';
        this._preview='';this._waitState(state);
      }
    }catch(err){this._say(err.message||'Space request could not be verified.',true);}
    finally{this._busy=false;this._render();}
  }
  async _clean(){
    if(this._busy||this._gesture||this._expect||!this._ready()||!this._toRobot||this._imageError||!ALLOWED.has(this._vac?.state))return;
    let plan, payload;
    try{payload=zonePayload(this._zones,this._repeats);plan=this._settingsPlan();}
    catch(err){this._say(err.message,true);this._render();return;}
    if(this._dry){
      this._preview=JSON.stringify({preview_only:true,settings:plan.map(([d,s,data,entity])=>({action:`${d}.${s}`,entity,data})),action:'vacuum.send_command',entity:this._entity,data:payload},null,2);
      this._say('Preview only. No settings or cleaning commands were sent.');this._q('details').open=true;this._render();return;
    }
    const guard=this._guard();if(guard){this._say(guard,true);this._render();return;}
    const state=this._vac.state;
    const calibrationAtStart=this._calKey;
    if(plan.length&&!window.confirm('Apply these settings and clean the selected zones? Changed settings may remain on the vacuum after this test run.'))return;
    this._busy=true;this._render();
    let attemptedSettings=false;
    try{
      await this._readBackForWrite();
      if(!this._hass.services?.vacuum?.send_command)throw new Error('vacuum.send_command is not available.');
      for(const cmd of plan){
        if(calibrationAtStart!==this._calKey||!ALLOWED.has(this._vac?.state)||this._guard())throw new Error('Robot, calibration or map changed before dispatch.');
        attemptedSettings=true;await this._call(...cmd);
      }
      if(calibrationAtStart!==this._calKey||!ALLOWED.has(this._vac?.state)||this._guard())throw new Error('Robot, calibration or map changed before dispatch.');
      await this._call('vacuum','send_command',payload);
      this._ownedZone=true;this._resumeCommand='resume_zoned_clean';this._zones=[];this._preview='';this._waitState(state);
    }catch(err){this._say(`${err.message||'Zone request failed.'}${attemptedSettings?' Some settings may already have changed.':''} No whole-floor command was sent.`,true);}
    finally{this._busy=false;this._render();}
  }
  async _transport(action){
    if(this._busy||this._dry||!this._ready()||!available(this._vac))return;
    const state=this._vac.state;
    if(action!=='locate'&&!transportAllowed(state,action))return;
    if(action==='resume'&&(!this._ownedZone||!!this._guard()))return;
    this._busy=true;this._render();
    try{
      await this._readBackForWrite();
      if(!available(this._vac)||(action!=='locate'&&!transportAllowed(this._vac.state,action)))throw new Error('Vacuum state changed; try again.');
      if(action==='resume'&&(!this._ownedZone||this._guard()))throw new Error('The paused zone is not confirmed.');
      if(action==='resume')await this._call('vacuum','send_command',{command:this._resumeCommand||'resume_zoned_clean'});
      else await this._call('vacuum',action);
      if(['stop','return_to_base'].includes(action)){this._ownedZone=false;this._resumeCommand=null;}
      if(action==='locate')this._say('Locate requested.');else this._waitState(state);
    }catch(err){this._say(err.message||'Vacuum action failed.',true);}
    finally{this._busy=false;this._render();}
  }
}

if(!customElements.get('vacuum-manager-card')){
  customElements.define('vacuum-manager-card',VacuumManagerCard);
  (window.customCards ||= []).push({type:'vacuum-manager-card',name:'Vacuum Manager',preview:false,description:'Zone-first Roborock control card'});
}

})();
