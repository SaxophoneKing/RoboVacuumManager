// Vacuum Manager Room Editor 0.3.5 / build b91ed05e20761456b3dd
(() => {
// Room outlines are simple polygons in source-image pixels; no robot coordinates here.
const EPS = 1e-6;
const same = (a,b) => Math.hypot(a.x-b.x,a.y-b.y) < EPS;
const cross = (a,b,c) => (b.x-a.x)*(c.y-a.y)-(b.y-a.y)*(c.x-a.x);
const edges = p => p.map((a,i) => [a,p[(i+1)%p.length]]);
const signedArea = p => edges(p).reduce((n,[a,b]) => n+a.x*b.y-b.x*a.y,0)/2;
const between = (n,a,b) => n>=Math.min(a,b)-EPS && n<=Math.max(a,b)+EPS;
const onEdge = (p,a,b) => Math.abs(cross(a,b,p))<EPS && between(p.x,a.x,b.x) && between(p.y,a.y,b.y);
function intersects(a,b,c,d){
  const s=cross(a,b,c),t=cross(a,b,d),u=cross(c,d,a),v=cross(c,d,b);
  return (s>EPS&&t< -EPS||s< -EPS&&t>EPS)&&(u>EPS&&v< -EPS||u< -EPS&&v>EPS)
    || onEdge(c,a,b)||onEdge(d,a,b)||onEdge(a,c,d)||onEdge(b,c,d);
}
function isInside(p,outline){
  if(edges(outline).some(([a,b])=>onEdge(p,a,b)))return false;
  return edges(outline).reduce((inside,[a,b])=>
    (a.y>p.y)!==(b.y>p.y) && p.x<(b.x-a.x)*(p.y-a.y)/(b.y-a.y)+a.x ? !inside : inside,false);
}
function simplify(points){
  const p=points.filter((v,i)=>!i||!same(v,points[i-1]));
  if(p.length>1&&same(p[0],p.at(-1)))p.pop();
  let changed=true;
  while(changed&&p.length>3){
    changed=false;
    for(let i=0;i<p.length;i++)if(onEdge(p[i],p[(i+p.length-1)%p.length],p[(i+1)%p.length])){
      p.splice(i,1);changed=true;break;
    }
  }
  return p;
}
function roomOutline(points){
  if(points.some(p=>!Number.isFinite(p.x)||!Number.isFinite(p.y)))throw new Error('Invalid outline point.');
  const p=simplify(points);
  if(p.length<3||p.length>160||Math.abs(signedArea(p))<4)throw new Error('The outline must enclose a usable space (3–160 vertices).');
  const e=edges(p);
  if(e.some(([a,b],i)=>edgeOverlap(a,b,...e[(i+1)%e.length])))throw new Error('The outline cannot double back.');
  for(let i=0;i<e.length;i++)for(let j=i+1;j<e.length;j++){
    if(j===i+1||i===0&&j===e.length-1)continue;
    if(intersects(...e[i],...e[j]))throw new Error('The outline cannot cross or touch itself.');
  }
  return signedArea(p)<0?p.reverse():p;
}
function project(p,a,b){
  const x=b.x-a.x,y=b.y-a.y;
  const t=Math.max(0,Math.min(1,((p.x-a.x)*x+(p.y-a.y)*y)/(x*x+y*y)));
  return {x:a.x+t*x,y:a.y+t*y};
}
function snapRoomBoundary(points,p,threshold){
  let best=null, distance=threshold;
  for(const [a,b] of edges(points)){
    const q=project(p,a,b),d=Math.hypot(q.x-p.x,q.y-p.y);
    if(d<=distance){best=q;distance=d;}
  }
  return best;
}
function edgeOverlap(a,b,c,d){
  if(Math.abs(cross(a,b,c))>=EPS||Math.abs(cross(a,b,d))>=EPS)return false;
  const key=Math.abs(a.x-b.x)>=Math.abs(a.y-b.y)?'x':'y';
  return Math.min(Math.max(a[key],b[key]),Math.max(c[key],d[key]))-
    Math.max(Math.min(a[key],b[key]),Math.min(c[key],d[key]))>EPS;
}
function subdivide(p,vertices){
  return edges(p).flatMap(([a,b])=>[a,...vertices.filter(v=>!same(v,a)&&!same(v,b)&&onEdge(v,a,b))
    .sort((v,w)=>Math.hypot(v.x-a.x,v.y-a.y)-Math.hypot(w.x-a.x,w.y-a.y))])
    .filter((v,i,all)=>!i||!same(v,all[i-1]));
}
function divideRoom(outline,line){
  const first=line[0],last=line.at(-1);
  if(line.length<2||same(first,last))throw new Error('Choose two different boundary points.');
  if(line.slice(1,-1).some(p=>!isInside(p,outline)))throw new Error('Bend points must stay inside the selected space.');
  for(let i=1;i<line.length;i++){
    const a=line[i-1],b=line[i];
    if(same(a,b)||!isInside({x:(a.x+b.x)/2,y:(a.y+b.y)/2},outline))throw new Error('Keep the dividing line inside the selected space.');
    for(const [c,d] of edges(outline))if(intersects(a,b,c,d)){
      const endTouch=i===1&&onEdge(first,c,d)||i===line.length-1&&onEdge(last,c,d);
      if(!endTouch||edgeOverlap(a,b,c,d))throw new Error('The dividing line may only touch the boundary at its endpoints.');
    }
    for(let j=1;j<i-1;j++)if(intersects(a,b,line[j-1],line[j]))throw new Error('The dividing line cannot cross itself.');
  }
  const p=subdivide(outline,[first,last]),n=p.length;
  const f=p.findIndex(v=>same(v,first)),l=p.findIndex(v=>same(v,last));
  if(f<0||l<0||f===l)throw new Error('Snap the two endpoints to the room boundary.');
  function walk(a,b){const r=[p[a]];for(let i=a;i!==b;)r.push(p[i=(i+1)%n]);return r;}
  const inside=line.slice(1,-1);
  const parts=[roomOutline(walk(f,l).concat([...inside].reverse())),roomOutline(walk(l,f).concat(inside))];
  if(Math.abs(parts.reduce((a,b)=>a+signedArea(b),0)-signedArea(outline))>1e-4)throw new Error('The line must divide the space into exactly two pieces.');
  return parts;
}
function mergeRooms(a,b){
  // Break both boundaries at shared endpoints before removing opposite edges.
  const aa=edges(subdivide(a,b)),bb=edges(subdivide(b,a)),used=new Set(),left=[];
  for(const [x,y] of aa){
    const i=bb.findIndex(([u,v],j)=>!used.has(j)&&same(u,y)&&same(v,x));
    if(i<0)left.push([x,y]);else used.add(i);
  }
  if(!used.size)throw new Error('Select two spaces that share a boundary, not just a corner.');
  left.push(...bb.filter((_,i)=>!used.has(i)));
  if(!left.length)throw new Error('The selected outlines do not form one room.');
  const [start,end]=left.shift(),points=[start];
  let cursor=end;
  while(!same(cursor,start)){
    points.push(cursor);
    const matches=left.map(([x],i)=>same(x,cursor)?i:-1).filter(i=>i>=0);
    if(matches.length!==1)throw new Error('These spaces do not merge into one simple outline.');
    cursor=left.splice(matches[0],1)[0][1];
  }
  if(left.length)throw new Error('The merged shape would contain a hole or a detached piece.');
  const merged=roomOutline(points);
  if(Math.abs(signedArea(merged)-signedArea(a)-signedArea(b))>1e-4)throw new Error('The selected spaces overlap or cannot be merged.');
  return merged;
}

function roomLabelPoint(p){
  // Choose the middle of the widest interval on several interior scanlines.
  const ys=p.map(v=>v.y), low=Math.min(...ys), height=Math.max(...ys)-low;
  let best=p[0], width=-1;
  for(const n of [.5,.4,.6,.3,.7,.2,.8,.1,.9]){
    const y=low+n*height;
    const xs=edges(p).filter(([a,b])=>(a.y>y)!==(b.y>y))
      .map(([a,b])=>a.x+(b.x-a.x)*(y-a.y)/(b.y-a.y)).sort((a,b)=>a-b);
    for(let i=0;i+1<xs.length;i+=2)if(xs[i+1]-xs[i]>width){
      width=xs[i+1]-xs[i];best={x:(xs[i]+xs[i+1])/2,y};
    }
  }
  return best;
}


const ROOM_BUILD = 'b91ed05e20761456b3dd';
const COLORS = ['#0072b2','#e69f00','#009e73','#cc79a7','#d55e00','#56b4e9','#7e67bc','#5c8b33'];
const svg = name => document.createElementNS('http://www.w3.org/2000/svg', name);
const uid = type => `${type}-${Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2,'0')).join('')}`;
const tuple = p => `${p.x},${p.y}`;
const option = (value,label) => new Option(label,value);
const pathOf = polygons => polygons.map(poly=>poly.map(ring=>`M ${ring.map(tuple).join(' L ')} Z`).join(' ')).join(' ');
const SYNC_MESSAGES = {
  synced:'Robot room boundaries match.', writer_unavailable:'Native boundary writing is not available for this Roborock connection.',
  not_requested:'Native boundary sync was not requested.', preview_only:'Preview only: no robot map write was sent.',
  not_allowed:'Robot map write was not allowed.', not_representable:'Not a single supported native split or merge.',
  robot_busy:'Robot is busy. No map write was sent.', local_after_readback:'Robot read-back did not match. Home Assistant’s layout remains authoritative.',
  map_changed:'The active map changed. No robot map write was sent.', readback_unavailable:'Robot map read-back was unavailable.',
  unconfirmed:'Robot map edit is unconfirmed. Refresh, review, and publish again to recheck before starting a Space job.',
};
const NATIVE_LINK_STATUS = {
  not_published:'No layout is published; robot segments can be inspected only.',
  map_changed:'Saved layout and current map do not match. No Area links were assumed and no layout was changed.',
  unconfirmed:'A native map write is unconfirmed. Review the saved layout before using Space Clean.',
  calibration_changed:'Review the saved layout and its calibration before using Space Clean.',
  invalid_layout:'The published layout has incomplete coverage or missing Areas.',
  current:'Comparing the published layout with the current cached robot map. Live cleaning rechecks the map.',
};
const PLAN_CHECKS = {
  multi_span_cut:'The line does not yield one continuous cut through a single connected component.', no_straight_transition:'No straight shared transition was found inside this segment.',
  not_two_pieces:'The proposed line does not cut the segment into exactly two pieces.',
  crosses_area:'Extending the cut would divide a Home Assistant Area.',
  disconnected_cut:'The published transition does not make one continuous cut between two connected pieces.',
  rounding_changes_cut:'Endpoint rounding changes the number of pieces.', invalid_coordinates:'The cut endpoints are out of range.',
  grid_tie:'A floor cell centre lies on the published or rounded cut.', grid_changed:'Rounding assigns a floor cell to the other side.',
  partial_cell:'Rounding changes a clipped floor cell.', no_floor_cell:'One side has no verified floor cell centre.',
  grid_limit:'The floor-grid verification limit was reached.', search_limit:'The cut-search limit was reached.',
  unsegmented:'The robot does not report a segment label on this floor.',
  no_verified_rejoin:'No complete split/merge sequence was found for this piece.',
};
const SURFACE_COLOR = '#52e4ff';
const ISSUE_COLORS = {overlap:'#e4425f',void:'#f19d19'};
const draftRegions = regions => regions.map(r=>r.intent?{id:r.id,area_id:r.area_id,polygons:r.intent}:r);
const zoneNumber = id => Number(id.match(/^(?:robot|zone)-(\d{1,12})$/)?.[1])||0;
const matchesSize = (a,b) => Array.isArray(a)&&a[0]===b[0]&&a[1]===b[1];

class VacuumManagerRoomEditor extends HTMLElement {
  constructor(){
    super();
    this.attachShadow({mode:'open'});
    this.shadowRoot.innerHTML=`
      <style>
        :host{display:block;padding:18px;color:var(--primary-text-color);box-sizing:border-box}
        main{max-width:1050px;margin:auto}
        header{display:flex;gap:12px;align-items:baseline;flex-wrap:wrap}
        a{color:var(--primary-color)}h1{font-size:1.55rem;margin:.3em 0}
        p{line-height:1.45}h2{font-size:1.15rem}
        .tools,.row,footer{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
        button,select,input{box-sizing:border-box;font:inherit;color:var(--primary-text-color);background:var(--card-background-color);border:1px solid var(--divider-color);border-radius:7px;padding:7px 10px;min-height:38px}
        button{cursor:pointer}button:disabled{opacity:.55;cursor:default}
        button[aria-pressed=true],.primary{border-color:var(--primary-color);font-weight:650}
        :focus-visible{outline:2px solid var(--primary-color);outline-offset:2px}
        svg{display:block;width:100%;height:clamp(220px,55vw,610px);margin:10px 0;background:var(--secondary-background-color)}
        svg[data-drawing=true]{cursor:crosshair}
        .inspector,.row{padding:8px;border:1px solid var(--divider-color);border-radius:7px;margin-bottom:6px}
        .row[data-selected=true]{border-color:var(--primary-color)}
        .row button{display:flex;align-items:center;gap:8px} .swatch{width:1em;height:1em;border-radius:3px;display:inline-block}
        .row select,.inspector select,#native-links select{max-width:100%}
        .row[data-kind=void]{border-inline-start:4px solid #f19d19}
        .row[data-kind=overlap]{border-inline-start:4px solid #e4425f}
        #status[data-error=true]{color:var(--error-color)}
        .muted{color:var(--secondary-text-color)}
        dialog{max-width:min(440px,85vw);background:var(--card-background-color);color:var(--primary-text-color);border:1px solid var(--divider-color);border-radius:12px;padding:20px}
        dialog::backdrop{background:#0007}dialog label{display:grid;gap:4px;margin:10px 0}
        #review,#change,#robot-review{padding:10px;border:1px solid var(--primary-color);border-radius:7px;margin:10px 0}
        [hidden]{display:none!important}
      </style>
      <main>
        <header><a href="/config/integrations">← Devices &amp; services</a><h1>Vacuum Manager · Room Editor</h1></header>
        <p class="muted" id="workspace-help"></p>
        <p id="status" role="status" aria-live="polite">Loading the configured map…</p>
        <div id="robot-top">
          <div class="tools">
            <button id="robot-start" class="primary">Start from robot map</button>
            <button id="robot-divide">Divide</button><button id="robot-merge">Merge</button>
            <button id="robot-undo">Undo</button><button id="robot-save" class="primary">Save draft</button>
            <button id="robot-refresh">Refresh map</button><button id="robot-reload">Reload saved draft</button>
          </div>
          <p id="robot-summary" class="muted"></p>
        </div>
        <div id="published-top" hidden>
        <div class="tools">
          <button id="trace">Trace room</button><button id="retrace">Retrace selected room</button><button id="divide">Divide</button><button id="merge">Merge</button>
          <button id="findsurface">Find surface changes</button><button id="picksurface">Pick transition on map</button>
          <button id="drawsurface">Draw alignment</button>
          <button id="finish" hidden>Finish outline</button><button id="vertex" hidden>Undo point</button>
          <button id="replace" hidden>Start replacement draft</button>
          <button id="cancel" hidden>Cancel tool</button><button id="undo">Undo edit</button><button id="refresh">Refresh map</button><button id="reload">Reload saved layout</button>
        </div>
        <p id="coverage" role="status" class="muted"></p>
        <p id="surfacestate" class="muted" hidden></p>
        </div>
        <svg id="map" aria-label="Map showing room shapes, coverage issues, and boundary previews" viewBox="0 0 1 1">
          <image preserveAspectRatio="none"/><g id="footprint" pointer-events="none"/><g id="regions"/><g id="issues"/><g id="surface"/><g id="sketch" pointer-events="none"/>
        </svg>
        <div id="robot-bottom">
          <section id="robot-review" aria-labelledby="robot-review-title" hidden>
            <h2 id="robot-review-title"></h2><p id="robot-review-detail"></p>
            <div class="tools" id="robot-picks" aria-label="Division choices"></div>
            <button id="robot-apply" class="primary">Apply division</button>
          </section>
          <button id="robot-cancel" hidden>Cancel tool</button>
          <section id="robot-zone-list" aria-label="Draft zones" hidden><h2>Zones</h2><div class="tools" id="robot-zones"></div></section>
        </div>
        <div id="published-bottom" hidden>
        <div id="surfacechoices" class="tools" aria-label="Surface alignment suggestions" hidden></div>
        <section id="change" aria-labelledby="changetitle" hidden>
          <form id="changeform">
            <h2 id="changetitle"></h2><p id="changetext"></p>
            <label id="decisionlabel">Assignment<select id="decision"></select></label>
            <div id="surfacesettings" hidden>
              <label>Shape<select id="surfaceshape"><option value="auto">Auto (straight first)</option><option value="straight">Straight</option>
                <option value="curve">Curve</option><option value="angled">Angled</option></select></label>
              <label id="cornerlabel" hidden>Corners<select id="surfacecorners"><option>1</option><option>2</option><option>3</option><option>4</option><option>5</option></select></label>
              <p id="fitstate" role="status"></p>
              <button id="refitsurface" type="button">Preview fit</button><button id="undoanchor" type="button" hidden>Undo point</button>
            </div>
            <footer><button id="applychange" type="submit" class="primary">Apply to draft</button><button id="closechange" type="button">Cancel</button></footer>
          </form>
        </section>
        <div class="inspector" id="inspector" hidden></div>
        <h2>Area assignments</h2>
        <div id="list"></div>
        <details id="native-links">
          <summary>Robot rooms &amp; Assist</summary>
          <p>Check published room links or compare the current editor layout with the cached robot map. Neither check sends robot commands.</p>
          <button id="check-native" type="button">Check robot-room links</button>
          <button id="plan-native" type="button">Preview robot changes</button>
          <section id="division-choices" hidden aria-label="Room division review">
            <p id="division-summary" role="status"></p>
            <label id="division-pick-label" hidden>Compare a division on the map <select id="division-pick"></select></label>
            <p id="division-detail" hidden></p>
            <button id="division-keep" type="button" hidden>Keep drawn division</button>
            <button id="division-use" type="button" hidden>Use robot division</button>
            <button id="division-reset" type="button" hidden>Reopen kept divisions</button>
          </section>
          <section id="native-plan" hidden aria-label="Robot room change preview">
            <p id="native-plan-summary" role="status"></p>
            <label id="native-step-label" hidden>Show proposed change on map <select id="native-step"></select></label>
            <details><summary>Current robot segment overlaps</summary><ul id="native-plan-inventory"></ul></details>
            <section id="native-plan-blocker-box" hidden aria-label="Unresolved native boundaries">
              <p>Unresolved segments and rejected checks</p><ul id="native-plan-blockers"></ul>
              <label id="native-block-label" hidden>Show unresolved piece on map <select id="native-block"></select></label>
            </section>
          </section>
          <p id="native-summary" role="status"></p><ul id="native-results" hidden></ul>
          <label id="native-pick-label" hidden>Preview robot segment on map <select id="native-pick"></select></label>
          <button id="native-adopt" type="button" hidden>Use outline for selected room</button>
        </details>
        <div id="review" hidden></div><label id="native-label" hidden><input id="sync-native" type="checkbox"> Try verified native room sync on publish</label><button type="button" id="native-preview" hidden>Preview robot sync</button>
        <footer><button id="preview" class="primary">Review layout</button><button id="save" class="primary" hidden>Publish layout</button></footer>
        <dialog id="newroom" aria-labelledby="roomtitle">
          <form id="newform">
            <h2 id="roomtitle">New Room</h2>
            <p>Creates a Home Assistant Area when you publish. No devices or entities will be added.</p>
            <label>Room name<input id="name" maxlength="64" required></label>
            <label>Floor<select id="floor"></select></label>
            <footer><button type="submit" class="primary">Assign in draft</button><button id="closeroom" type="button">Cancel</button></footer>
          </form>
        </dialog>
        </div>
        <p><button id="workspace-toggle">Open published layout tools</button></p>
      </main>`;
    this.regions=[];this.issues=[];this.surfaceHints=[];this.newRooms=[];this.undo=[];this.points=[];this._mounted=false;
    this._robotWorkspace=true;this._bind();this._bindRobot();this._render();
  }
  q(id){return this.shadowRoot.getElementById(id);}
  connectedCallback(){this._mounted=true;this._maybeLoad();}
  disconnectedCallback(){
    this._mounted=false;this._generation=(this._generation||0)+1;this._loading=false;this._busy=false;this._started=false;
    if(this._imageUrl)URL.revokeObjectURL(this._imageUrl);
    this._imageUrl=null;this._source=null;this._data=null;this._size=null;
  }
  set hass(value){
    this._hass=value;this._maybeLoad();
    const state=this._mapState();
    if(!this._robotWorkspace&&this._mounted&&this._started&&!this._loading&&!this._busy&&this._data&&state&&state!==this._seenMap&&
        !this.dirty&&!this.mode&&!this.review&&!this.pending&&!this.q('newroom').open)void this._load();
  }
  _mapState(){return this._hass?.states?.[this._data?.map_entity]?.state;}
  _maybeLoad(){if(this._mounted&&this._hass&&!this._started&&!this._loading){this._started=true;void this._load();}}
  _setStatus(text,error=false){const n=this.q('status');n.textContent=text;n.dataset.error=String(error);}
  _bind(){
    for(const id of ['trace','retrace','divide','merge'])this.q(id).onclick=()=>this._start(id);
    this.q('replace').onclick=()=>{
      if(this.stale&&window.confirm('Start a replacement draft? The published layout will remain until you publish again.')){
        this._snapshot();this.stale=false;this.replaceLayout=true;this._setStatus('Replacement draft started. Assign voids or trace new rooms.');this._render();
      }
    };
    this.q('findsurface').onclick=()=>void this._findSurface();
    this.q('picksurface').onclick=()=>this._beginSurface(false);
    this.q('drawsurface').onclick=()=>this._beginSurface(true);
    this.q('surfaceshape').onchange=this.q('surfacecorners').onchange=()=>this._surfaceOptions();
    this.q('refitsurface').onclick=()=>void this._refitSurface();
    this.q('undoanchor').onclick=()=>{if(this.pending?.kind!=='surface')return;this.points.pop();this.pending.changed=true;this.pending.ready=false;this.pending.error=null;this._render();};
    this.q('finish').onclick=()=>void this._finishTrace();
    this.q('vertex').onclick=()=>{this.points.pop();this._render();};
    this.q('cancel').onclick=()=>this._cancel();
    this.q('undo').onclick=()=>{const prior=this.undo.pop();if(prior){Object.assign(this,prior);this._cancel();}};
    this.q('refresh').onclick=()=>{if(!this._loading&&!this._busy&&!this.mode&&!this.pending&&!this.review)void this._load(true);};
    this.q('reload').onclick=()=>{
      if(!this._loading&&!this._busy&&(!this.dirty||window.confirm('Discard draft edits and reload the saved layout and map?')))void this._load();
    };
    this.q('map').onclick=e=>this._robotWorkspace?this._robotMapClick(e):this._mapClick(e);
    this.q('map').onpointermove=e=>{
      if(!this._robotWorkspace||this.mode!=='divide'||!this.points.length||this._busy)return;
      const p=this._point(e),line=this.q('sketch').querySelector('[data-draw-guide]');
      if(line)line.setAttribute('points',p?`${tuple(this.points[0])} ${tuple(p)}`:'');
    };
    this.q('map').onpointerleave=()=>this.q('sketch').querySelector('[data-draw-guide]')?.setAttribute('points','');
    this.q('closeroom').onclick=()=>this.q('newroom').close();
    this.q('newroom').onclose=()=>{this.areaIntent=null;this._render();};
    this.q('newform').onsubmit=e=>{e.preventDefault();void this._addArea();};
    this.q('closechange').onclick=()=>{
      const surface=this.pending?.kind==='surface';this.pending=null;this.points=[];this._render();
      if(surface)this.q('surfacechoices').querySelector('button')?.focus();
    };
    this.q('changeform').onsubmit=e=>{e.preventDefault();void this._applyChange();};
    this.q('preview').onclick=()=>{if(this._publishable()){this.q('sync-native').checked=false;this.review=true;this._render();}};
    this.q('save').onclick=()=>void this._save();
    this.q('native-preview').onclick=()=>void this._previewNative();
    this.q('check-native').onclick=()=>void this._inspectNative();
    this.q('plan-native').onclick=()=>void this._inspectNative(true);
    for(const id of ['native-step','native-pick','native-block','division-pick']){
      this.q(id).onchange=()=>{this._showNativeLayer(id);this._render();};
    }
    this.q('division-keep').onclick=()=>this._keepDivision();
    this.q('division-use').onclick=()=>void this._applyDivision();
    this.q('division-reset').onclick=()=>{this._keptDivisions?.clear();this._render();};
    this.q('native-links').ontoggle=()=>this._render();
    this.q('native-adopt').onclick=()=>void this._adoptNative();
  }
  async _load(keepDraft=false){
    if(this._robotWorkspace)return this._loadRobot(keepDraft);
    if(!this._hass?.user?.is_admin){this._setStatus('A Home Assistant administrator account is required.',true);return;}
    const retain=keepDraft&&this.dirty;
    const prior={revision:this._data?.layout?.revision||0,signature:this._data?.signature,source:this._source,
      selected:this.selected,replace:this.replaceLayout};
    const observed=this._mapState();
    this._seenMap=observed;
    this.surfaceHints=[];this._native=null;this._division=null;this._keptDivisions=new Set();this._loading=true;this._setStatus('Loading the configured robot map…');this._render();
    const gen=this._generation=(this._generation||0)+1;
    let url;
    try{
      const data=await this._hass.callWS({type:'vacuum_manager/room_layout/get'});
      if(data.build_id!==ROOM_BUILD)throw new Error('Room editor and backend builds do not match. Reload Home Assistant.');
      if(gen!==this._generation)return;
      if(!observed)this._seenMap=this._hass?.states?.[data.map_entity]?.state;
      const source=data.source;
      let blob;
      if(source){
        // Display the PNG from the very same admin-only map snapshot as the floor grid.
        const raw=atob(source.image);
        blob=new Blob([Uint8Array.from(raw,c=>c.charCodeAt(0))],{type:'image/png'});
      }else{
        const message=data.source_error||'Robot floor coverage is unavailable. Publish is blocked.';
        if(retain)throw new Error(message);
        this._setStatus(message,true);this._size=null;this._source=null;this._needsRefresh=true;
        this._data=data;this.regions=[];this.issues=[];this.points=[];this.newRooms=[];this.undo=[];
        this.selected=null;this.pending=null;this.mode=null;this.review=false;this.dirty=false;
        return;
      }
      url=URL.createObjectURL(blob);
      const probe=new Image();probe.src=url;await probe.decode();
      if(gen!==this._generation)return;
      const size=[probe.naturalWidth,probe.naturalHeight];
      if(!matchesSize(source.size,size)||!size.every(n=>n>0&&n<=20000))throw new Error('The cached PNG and robot floor grid do not align.');
      let view=source;
      if(retain){
        if(!prior.source||data.signature!==prior.signature||(data.layout?.revision||0)!==prior.revision||data.stale&&!prior.replace){
          throw new Error('The map frame or saved revision changed. The draft cannot be moved onto it.');
        }
        view=await this._hass.callWS({type:'vacuum_manager/room_layout/draft',action:'analyze',
          signature:data.signature,footprint:source.identity,revision:prior.revision,replace_layout:prior.replace,
          regions:draftRegions(this.regions),new_rooms:this.newRooms});
        if(gen!==this._generation)return;
      }
      this._installMap(url,size);url=null;
      this._data={...data,source:undefined};
      this._source={identity:source.identity,surfaceId:source.surface_id,outline:source.outline,unresolved:source.unresolved,scan:source.scan,unknown:source.unknown};
      this.regions=view.regions;this.issues=view.issues;this.canPublish=view.can_publish;
      this.stale=data.stale&&!(retain&&prior.replace);
      this.newRooms=retain?this.newRooms.filter(p=>this._activeRooms().some(r=>r.area_id===p.id)):[];
      this.undo=[];this.mode=null;this.points=[];this.pending=null;this.review=false;this.replaceLayout=retain&&prior.replace;
      const active=this._activeRooms();
      this.selected=(retain&&active.some(r=>r.id===prior.selected)?prior.selected:null)||this.issues[0]?.id||active[0]?.id;
      this.dirty=retain;this._needsRefresh=false;
      this._setStatus(retain?'Draft kept and rechecked on the latest map. Edit undo history was cleared.':
        this.stale?'The saved layout belongs to a different map or transform. It has not been changed.':
        data.layout&&data.layout.schema!==3?'Loaded saved outlines. Retrace a room if its older outline clipped out blocked floor.':
        data.layout&&data.layout.footprint!==source.identity?'Floor changed since publication. Coverage was rechecked without changing saved room boundaries.':
        'Select a room or coverage issue on the map or in Area Assignments.');
    }catch(err){
      if(gen===this._generation){
        this._needsRefresh=true;
        this._setStatus(`${err.message||'Unable to open the room editor.'}${retain?' Draft retained; retry Refresh map or use Reload saved layout.':''}`,true);
      }
    }
    finally{if(url)URL.revokeObjectURL(url);if(gen===this._generation){this._loading=false;this._render();}}
  }
  _bindRobot(){
    this.q('workspace-toggle').onclick=()=>{
      if(this._busy||this._loading||this.dirty&&!window.confirm('Discard unsaved changes and switch workspaces?'))return;
      this._robotWorkspace=!this._robotWorkspace;
      this._source=null;this._data=null;this._size=null;this.regions=[];this.issues=[];this.surfaceHints=[];
      this.newRooms=[];this.points=[];this.undo=[];this.pending=null;this.mode=null;this.review=false;this.dirty=false;
      void this._load();
    };
    this.q('robot-start').onclick=()=>void this._startRobotDraft();
    for(const id of ['divide','merge'])this.q(`robot-${id}`).onclick=()=>this._robotTool(id);
    this.q('robot-cancel').onclick=()=>this._cancelRobot();
    this.q('robot-apply').onclick=()=>this._applyRobot();
    this.q('robot-undo').onclick=()=>{
      const prior=this.undo.pop();
      if(prior){Object.assign(this,prior);this._cancelRobot('Undid the last draft change.');}
    };
    this.q('robot-save').onclick=()=>void this._saveRobot();
    this.q('robot-refresh').onclick=()=>void this._loadRobot(true);
    this.q('robot-reload').onclick=()=>{
      if(!this.dirty||window.confirm('Discard unsaved changes and reopen the last saved robot-map draft?'))void this._loadRobot();
    };
  }
  _robotRequest(action,extra={}){
    return this._hass.callWS({type:'vacuum_manager/room_layout/robot_draft',action,...(action!=='get'&&{
      signature:this._data.signature,footprint:this._source.identity,revision:this._data.revision}),...extra});
  }
  async _loadRobot(keep=false){
    if(!this._hass?.user?.is_admin){this._setStatus('A Home Assistant administrator account is required.',true);this._render();return;}
    if(this._busy||this._loading)return;
    const retain=keep&&this.dirty, prior=this._data, fp=this._source;
    this._loading=true;this._setStatus('Loading the cached robot map…');this._render();
    const gen=this._generation=(this._generation||0)+1;
    let url;
    try{
      const data=await this._robotRequest('get');
      if(gen!==this._generation)return;
      if(data.build_id!==ROOM_BUILD)throw new Error('Room editor and backend builds do not match. Reload Home Assistant.');
      const source=data.source;
      if(retain&&(data.signature!==prior?.signature||source.identity!==fp?.identity||data.revision!==prior?.revision)){
        throw new Error('The map or saved draft changed. Unsaved edits cannot be moved onto it.');
      }
      const raw=atob(source.image);
      url=URL.createObjectURL(new Blob([Uint8Array.from(raw,c=>c.charCodeAt(0))],{type:'image/png'}));
      const probe=new Image();probe.src=url;await probe.decode();
      if(gen!==this._generation)return;
      const size=[probe.naturalWidth,probe.naturalHeight];
      if(!matchesSize(source.size,size)||!size.every(n=>n>0&&n<=20000))throw new Error('The cached PNG and robot floor grid do not align.');
      this._installMap(url,size);url=null;
      this._data={...data,source:undefined,regions:undefined};
      this._source={identity:source.identity,outline:source.outline,unresolved:source.unresolved,surfaceId:source.surface_id};
      this.stale=false;this._needsRefresh=false;
      if(!retain){
        this.regions=data.regions;this.dirty=false;this.undo=[];
        this.selected=this.regions[0]?.id;
      }
      this.issues=[];this.mode=null;this.points=[];this.pending=null;
      this._setStatus(source.unresolved?'Some floor cells are unclassified. Wait for a complete cached map, then refresh.':
        retain?'Unsaved edits kept against the same map and saved revision.':
        data.stale?'Your saved draft belongs to a different map or footprint. It has not changed. Start a fresh draft or restore the matching map.':
        data.revision?'Reopened the saved robot-map draft. Select a zone on the map or in the list.':
        'Select Start from robot map to bring in the robot’s current zones.',Boolean(source.unresolved||data.stale));
    }catch(err){
      if(gen===this._generation){
        this._needsRefresh=true;
        if(!retain){this._size=null;this._source=null;this.regions=[];this.dirty=false;this.undo=[];this.pending=null;this.mode=null;this.points=[];}
        this._setStatus(`${err.message||'Unable to load the cached robot map.'}${retain?' Draft kept in this tab. Use Reload saved draft to discard unsaved changes.':''}`,true);
      }
    }finally{
      if(url)URL.revokeObjectURL(url);
      if(gen===this._generation){this._loading=false;this._render();}
    }
  }
  _installMap(url,size){
    if(this._imageUrl)URL.revokeObjectURL(this._imageUrl);
    this._imageUrl=url;this._size=size;
    const image=this.q('map').querySelector('image');
    image.setAttribute('width',size[0]);image.setAttribute('height',size[1]);image.setAttribute('href',url);
    this.q('map').setAttribute('viewBox',`0 0 ${size.join(' ')}`);
  }
  _robotReady(){return this._editable()&&!this._source?.unresolved;}
  _rememberRobot(){
    this.undo.push({regions:this.regions,selected:this.selected,dirty:this.dirty});
    if(this.undo.length>30)this.undo.shift();
  }
  _cancelRobot(status='No draft changes applied.'){
    this.mode=null;this.points=[];this.pending=null;this._setStatus(status);this._render();
  }
  async _startRobotDraft(){
    if(!this._robotReady()||this.mode||this.pending)return;
    if((this.regions.length||this._data.revision)&&!window.confirm('Start fresh from the cached robot map? This replaces the editor’s working draft. Your previous saved draft stays until you save again; the published layout stays active.'))return;
    await this._perform(async()=>{
      const result=await this._robotRequest('start');
      return ()=>{
        this._rememberRobot();this.regions=result.regions;this.selected=this.regions[0]?.id;this.dirty=true;
        this._cancelRobot('Seeded from the robot map. Select a zone, then Divide or Merge.');
      };
    });
  }
  _robotTool(kind){
    if(!this._robotReady()||!this._chosen()||this.mode||this.pending)return;
    this.mode=kind;this.points=[];
    this._setStatus(kind==='divide'?'Mark two ends across the selected zone. Extend to its outside edges; it is OK to cross walls or obstacles between the ends.':
      'Select the second zone on the map or in the list, then review the merge.');
    this._render();
  }
  _robotPick(id){
    if(this.mode==='merge'){
      if(id&&id!==this.selected)void this._proposeRobot('merge',{other:id});
      return;
    }
    if(!this.mode&&id&&id!==this.selected){this.selected=id;this._render();}
  }
  _robotMapClick(e){
    if(!this._robotReady()||this.pending)return;
    const p=this._point(e);if(!p)return;
    if(this.mode==='divide'){
      if(!this.points.length){this.points=[p];this._setStatus('Now mark the other end of the dividing line.');this._render();}
      else void this._proposeRobot('divide',{points:[this.points[0],p].map(v=>[v.x,v.y]),
        new_id:`zone-${Math.max(...this.regions.map(r=>zoneNumber(r.id)))+1}`,
        ...(this._source.surfaceId&&{surface_id:this._source.surfaceId})});
    }else this._robotPick(e.target.dataset?.region);
  }
  async _proposeRobot(kind,extra){
    if(!this._robotReady()||!this._chosen()||this.pending)return;
    const first=this.selected;
    await this._perform(async()=>{
      const result=await this._robotRequest(kind,{first,regions:this.regions,...extra});
      return ()=>{
        this.points=[];this.mode=null;
        this.pending={kind,first,other:extra.other,choices:result.choices,choice:0,separate:result.separate_pieces};
        this._setStatus(kind==='divide'?'Review the two sides. Nothing changes until you apply a division.':
          'Review the combined zone. Nothing changes until you apply the merge.');
      };
    });
  }
  _applyRobot(){
    if(!this._robotReady()||!this.pending)return;
    const {first,other,choices,choice}=this.pending;
    const next=choices[choice].changes;
    this._rememberRobot();
    this.regions=[...this.regions.flatMap(r=>r.id===first?next.slice(0,1):r.id===other?[]:[r]),...next.slice(1)];
    this.selected=first;this.dirty=true;this._cancelRobot('Draft updated. Undo or save when ready.');
  }
  async _saveRobot(){
    if(!this._robotReady()||this.mode||this.pending||!this.dirty||!this.regions.length)return;
    await this._perform(async()=>{
      const saved=await this._robotRequest('save',{regions:this.regions});
      return ()=>{
        this._data={...this._data,revision:saved.revision};this.regions=saved.regions;this.dirty=false;this.undo=[];
        this._setStatus(`Draft revision ${saved.revision} saved in Home Assistant. The published layout and robot map are unchanged.`);
      };
    });
  }
  _robotLabel(zone,index){
    return zone.id==='robot-unlabeled'?'Unlabeled':String(zoneNumber(zone.id)||index+1);
  }
  _renderRobot(){
    const ready=this._robotReady(), review=this.pending, tools=ready&&!this.mode&&!review;
    const select=this._chosen();
    const notice=this.q('robot-summary');
    notice.textContent=!this._source?'':this.regions.length?
      `${this.regions.length} zone${this.regions.length===1?'':'s'} · each point of traversable floor is assigned once · ${this.dirty?'unsaved changes':'draft saved'}`:
      'No active draft. Start with the zones reported by the robot.';
    this.q('robot-start').disabled=!tools;
    this.q('robot-divide').disabled=!tools||!select||this.regions.length>=48;
    this.q('robot-merge').disabled=!tools||!select||this.regions.length<2;
    for(const id of ['divide','merge'])this.q(`robot-${id}`).setAttribute('aria-pressed',String(this.mode===id));
    this.q('robot-undo').disabled=!tools||!this.undo.length;
    this.q('robot-save').disabled=!tools||!this.dirty||!this.regions.length;
    this.q('robot-refresh').disabled=this._loading||this._busy||Boolean(this.mode||review);
    this.q('robot-reload').disabled=this._loading||this._busy;
    this.q('robot-cancel').hidden=!this.mode&&!review;this.q('robot-cancel').disabled=this._busy;
    this.q('robot-cancel').textContent=review?'Keep current zones':'Cancel tool';
    this.q('robot-review').hidden=!review;
    this.q('robot-apply').disabled=!ready||!review;
    const picks=this.q('robot-picks'), list=this.q('robot-zones');
    picks.replaceChildren();list.replaceChildren();
    if(review){
      this.q('robot-review-title').textContent=review.kind==='divide'?'Review division':'Review merge';
      this.q('robot-review-detail').textContent=review.kind==='merge'?(review.separate?
        'One zone will own all the highlighted pieces. No floor will be added between them.':'The shared divider will be removed in the draft.'):
        review.choices.length>1?'Compare the available lines. The drawn line stays selected unless you choose an alternative.':
        'The line produces two zones, which may each contain more than one piece of floor.';
      if(review.choices.length>1)for(const [index,choice] of review.choices.entries()){
        const button=document.createElement('button');button.type='button';
        button.textContent={drawn:'Drawn line',surface:'Carpet transition',robot:'Original robot divider'}[choice.id];
        button.setAttribute('aria-pressed',String(review.choice===index));button.disabled=!ready;
        button.onclick=()=>{review.choice=index;this._render();this.q('robot-picks').children[index]?.focus();};picks.append(button);
      }
      this.q('robot-apply').textContent=review.kind==='divide'?'Apply division':'Apply merge';
    }
    for(const [index,zone] of this.regions.entries()){
      const button=document.createElement('button');button.type='button';button.dataset.zoneId=zone.id;
      button.textContent=zone.id==='robot-unlabeled'?'Unlabeled at import':`Zone ${this._robotLabel(zone,index)}`;
      button.setAttribute('aria-pressed',String(zone.id===this.selected));
      button.disabled=!ready||Boolean(review)||this.mode==='divide'||this.mode==='merge'&&zone.id===this.selected;
      button.onclick=()=>{this._robotPick(zone.id);this.q('robot-zones').children[index]?.focus();};list.append(button);
    }
    this.q('robot-zone-list').hidden=!this.regions.length;
    this.q('map').toggleAttribute('hidden',!this._size);
    this.q('map').dataset.drawing=String(this.mode==='divide');
    this._drawRobot();
  }
  _drawRobot(){
    const floor=this.q('footprint'), rooms=this.q('regions'), sketch=this.q('sketch');
    for(const layer of [floor,rooms,sketch,this.q('issues'),this.q('surface')])layer.replaceChildren();
    if(!this._size||!this._source)return;
    const rim=this._path(this._source.outline,'#42bdab',0,false);
    rim.setAttribute('stroke-dasharray','3 3');floor.append(rim);
    const pending=this.pending, choice=pending?.choices[pending.choice];
    for(const [i,r] of this.regions.entries()){
      if(pending&&(r.id===pending.first||r.id===pending.other))continue;
      const selected=r.id===this.selected,el=this._path(r.polygons,COLORS[i%COLORS.length],pending?'.20':selected?'.56':'.35',selected);
      el.dataset.region=r.id;rooms.append(el);
      this._label(r.polygons,this._robotLabel(r,i),rooms,.04);
    }
    if(choice){
      const first=this.regions.findIndex(r=>r.id===pending.first);
      for(const [i,r] of choice.changes.entries()){
        rooms.append(this._path(r.polygons,COLORS[(first+i)%COLORS.length],'.64',i===0));
        this._label(r.polygons,choice.changes.length===2?(i?'B':'A'):'Merged',rooms,.04);
      }
      for(const item of pending.choices){
        if(item===choice)continue;
        const color=item.id==='robot'?'#ff79da':item.id==='surface'?SURFACE_COLOR:'#fff';
        for(const line of item.lines)sketch.append(this._surfaceLine(line,color,2,true));
      }
      for(const line of choice.lines){
        const color=choice.id==='robot'?'#ff79da':choice.id==='surface'?SURFACE_COLOR:'#fff';
        sketch.append(this._surfaceLine(line,'#202020',6,false),this._surfaceLine(line,color,3,false));
      }
    }
    if(this.mode==='divide'&&this.points.length){
      const guide=this._surfaceLine([],'white',2,true);guide.setAttribute('data-draw-guide','');sketch.append(guide);
    }
    for(const p of this.points){
      const dot=svg('circle');dot.setAttribute('cx',p.x);dot.setAttribute('cy',p.y);
      dot.setAttribute('r',Math.min(...this._size)*.009);dot.setAttribute('fill','#fff');dot.setAttribute('stroke','#173741');sketch.append(dot);
    }
  }
  _snapshot(){
    this.undo.push({regions:this.regions,issues:this.issues,newRooms:this.newRooms,selected:this.selected,
      dirty:this.dirty,stale:this.stale,replaceLayout:this.replaceLayout,canPublish:this.canPublish});
    if(this.undo.length>30)this.undo.shift();
    this.dirty=true;this.review=false;
  }
  _cancel(){this.surfaceHints=[];this.mode=null;this.points=[];this.pending=null;this.review=false;this._render();}
  _activeRooms(){return this.regions.filter(r=>r.polygons.length>0);}
  _chosen(){return this._activeRooms().find(r=>r.id===this.selected);}
  _issue(){return this.issues.find(i=>i.id===this.selected);}
  _editable(){return Boolean(this._source&&this._size&&!this._loading&&!this._busy&&!this.stale&&!this._needsRefresh);}
  _publishable(){
    const old=this._data?.layout;
    return this._editable()&&(this.dirty||Boolean(old))&&this.canPublish&&!this.mode&&!this.pending;
  }
  _start(mode){
    if(!this._editable()||mode!=='trace'&&!this._chosen())return;
    if(mode==='trace'&&this.regions.length>=48){this._setStatus('This layout already has 48 regions.',true);return;}
    this.surfaceHints=[];this.mode=mode;this.points=[];this.review=false;
    this._setStatus({trace:'Click the corners of a new room in order, then Finish outline. Outside floor will be clipped.',
      retrace:'Draw a replacement boundary for this room. Its Area assignment will be kept.',
      divide:'Start near the dashed room boundary, add optional bends, then finish near the boundary.',
      merge:'Click a neighboring room to merge into the selected room.'}[mode]);this._render();
  }
  async _finishTrace(){
    try{
      const old=this.mode==='retrace'?this._chosen():null;
      const points=roomOutline(this.points),id=old?.id||uid('region');
      const next=[...this.regions.filter(r=>r!==old),{id,points,area_id:old?.area_id||null}];
      await this._update(next,this.newRooms,{action:'trace',first:id},id);
    }catch(err){this._setStatus(err.message,true);}
  }
  _point(e){
    const m=this.q('map').getScreenCTM();if(!m)return null;
    const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(m.inverse());
    return p.x>=0&&p.y>=0&&p.x<=this._size[0]&&p.y<=this._size[1]?{x:p.x,y:p.y}:null;
  }
  _mapClick(e){
    if(!this._editable()||this.review)return;
    const p=this._point(e);if(!p)return;
    if(this.pending){
      const c=this.pending;
      if(c.kind==='surface'&&c.context.manual&&this.points.length<this._surfacePointCount(c)){
        this.points.push(p);c.ready=false;c.changed=true;c.error=null;this._render();
      }
      return;
    }
    if(['surface-pick','surface-seam'].includes(this.mode)){
      void this._findSurface(p,this.mode==='surface-seam');return;
    }
    const {region,issue,surface}=e.target.dataset||{};
    if(surface&&!this.mode){
      const hint=this.surfaceHints.find(s=>(s.target||s.id)===surface);
      if(hint)this._offerSurface(hint);
      return;
    }
    if(['trace','retrace'].includes(this.mode)){
      if(this.points.length>=160){this._setStatus('The outline has reached the 160-point limit.',true);return;}
      this.points.push(p);
    }else if(this.mode==='divide'){
      const room=this._chosen(),threshold=Math.max(3,Math.min(20,Math.min(...this._size)*.035));
      let nearest=null,best=Infinity;
      for(const rings of room.intent)for(const ring of rings){
        const hit=snapRoomBoundary(ring,p,threshold);
        if(hit){const distance=Math.hypot(hit.x-p.x,hit.y-p.y);if(distance<best){nearest=hit;best=distance;}}
      }
      if(!this.points.length){
        if(!nearest){this._setStatus('Start closer to the selected room boundary.',true);return;}
        this.points=[nearest];
      }else if(nearest){
        void this._propose('divide',room,null,[...this.points,nearest].map(v=>[v.x,v.y]));return;
      }else if(this.points.length<39)this.points.push(p);
      else {this._setStatus('Finish near the boundary or undo a bend.',true);return;}
    }else if(this.mode==='merge'){
      if(region)void this._merge(region);return;
    }else if(issue||region)this.selected=issue||region;
    this._render();
  }
  async _merge(id){
    const current=this._chosen(),other=this._activeRooms().find(r=>r.id===id);
    if(current&&other&&current!==other)await this._propose('merge',current,other);
  }
  async _propose(kind,region,other,points){
    await this._perform(async()=>{
      const result=await this._call('draft',this.regions,this.newRooms,{action:kind,first:region.id,
        ...(other&&{other:other.id}),...(points&&{points})});
      return ()=>this._offer({kind,region,other,parts:result.parts,intent:result.intent});
    });
  }
  _beginSurface(manual){
    if(!this._editable()||this.mode||this.pending||this.review||!this.canPublish||!manual&&!this._source?.surfaceId)return;
    this.surfaceHints=[];this.points=[];this.mode=manual?'surface-seam':'surface-pick';
    this._setStatus(manual?'Click the shared room boundary you want to redraw.':'Click near the carpet transition you want to use.');
    this._render();
  }
  _surfaceArgs(context){
    const {manual,picked,shape,corners,target,points}=context;
    return {...(!manual&&{surface_id:this._source.surfaceId}),...(manual&&{surface_manual:true}),
      ...(picked&&{surface_pick:[picked.x,picked.y]}),...(shape&&{surface_shape:shape,surface_corners:corners}),
      ...(target&&{surface_target:target}),...(points?.length&&{points:points.map(p=>[p.x,p.y])})};
  }
  async _findSurface(picked=null,manual=false){
    if((this.mode&&!picked)||this.pending||this.review||!this.canPublish||!manual&&!this._source?.surfaceId)return;
    this.surfaceHints=[];
    const context={picked,manual};
    await this._perform(async()=>{
      const result=await this._call('draft',this.regions,this.newRooms,{action:'surface_find',...this._surfaceArgs(context)});
      return ()=>{
        this.mode=null;this.surfaceContext=context;this.surfaceHints=result.suggestions;
        this._setStatus(this.surfaceHints.length?(manual?'Select the shared boundary to redraw.':
          'Select a highlighted line on the map or a room pair below to preview. Magenta marks the measured carpet edge.'):
          (manual?'No shared boundary was found there. Try closer to the seam.':picked?
            'No usable carpet transition was found near that point. Try a different point or Draw alignment.':
            'No unambiguous carpet transition matched a shared boundary. Try Pick transition on map or Draw alignment.'));
      };
    });
  }
  _offerSurface(hint){
    if(!this._editable()||this.mode||this.pending||this.review)return;
    const context={...this.surfaceContext,target:hint.target};
    this.pending={kind:'surface',hint,base:hint,context,shape:context.manual?'straight':'auto',corners:1};
    this.points=[];
    this.q('changetitle').textContent=context.manual?'Draw a shared boundary':'Preview surface alignment';
    this.q('changetext').textContent='Dashed white: current boundary. Magenta: carpet scan. Solid cyan: proposed boundary. Both rooms retain their Area assignments.';
    this.q('decisionlabel').hidden=true;
    this._render();this.q('change').querySelector('button').focus();
  }
  _surfacePointCount(change){return change.shape==='angled'?change.corners+2:change.shape==='curve'?3:2;}
  _surfaceOptions(){
    const c=this.pending;if(c?.kind!=='surface')return;
    c.shape=this.q('surfaceshape').value;c.corners=Number(this.q('surfacecorners').value);
    if(c.context.manual&&c.shape==='auto')c.shape='straight';
    c.hint=c.base;c.ready=false;c.changed=true;c.error=null;this.points=[];this._render();
  }
  async _refitSurface(){
    const c=this.pending;if(c?.kind!=='surface')return;
    if(c.context.manual&&this.points.length!==this._surfacePointCount(c))return;
    const request={...c.context,shape:c.shape,corners:c.corners,points:c.context.manual?[...this.points]:[]};
    await this._perform(async()=>{
      try{
        const result=await this._call('draft',this.regions,this.newRooms,{action:'surface_find',...this._surfaceArgs(request)});
        return ()=>{
          c.hint=result.suggestions[0]||{...c.base,id:null,line:[],reason:'This transition is no longer available. Cancel and check the map again.'};
          c.request=request;c.ready=Boolean(c.hint.id);c.changed=false;c.error=null;
        };
      }catch(err){
        return ()=>{c.error=err.message||'Unable to verify this fit.';c.ready=false;c.changed=true;};
      }
    });
  }
  _offer(change){
    this.pending=change;
    const divide=change.kind==='divide';
    this.q('changetitle').textContent=divide?'Review division':'Review merge';
    this.q('changetext').textContent=divide?'Choose which piece keeps the original Area. A piece without an Area will be a void.':'Choose which Area to keep. No existing Home Assistant Area will be deleted.';
    const choices=divide?[option('0','Keep original Area on Piece 1'),option('1','Keep original Area on Piece 2'),option('none','Leave both unassigned')]:
      [option('first',`Keep ${this._areaName(change.region.area_id)}`),option('second',`Keep ${this._areaName(change.other.area_id)}`),option('none','Leave unassigned')];
    this.q('decision').replaceChildren(...choices);
    this.q('decisionlabel').hidden=divide?!change.region.area_id:change.region.area_id===change.other.area_id;
    this._render();this.q('change').querySelector('button').focus();
  }
  async _applyChange(){
    const c=this.pending;if(!c||!this._editable())return;
    if(c.kind==='surface'){
      if(c.changed||!c.hint.id||c.context.manual&&!c.ready)return;
      await this._update(this.regions,this.newRooms,{action:'surface_apply',...this._surfaceArgs(c.request||c.context),
        surface_hint:c.hint.id},c.hint.rooms[0]);
      return;
    }
    const assignment=this.q('decision').value;
    const next=this.regions.filter(r=>r!==c.region&&r!==c.other);
    let selected=c.region.id;
    if(c.kind==='divide'){
      const keep=assignment==='none'?-1:Number(assignment),newId=uid('region');
      next.push(...c.intent.map((polygons,i)=>({id:i===(keep===1?0:1)?newId:c.region.id,polygons,area_id:i===keep?c.region.area_id:null})));
      selected=newId;
    }else next.push({id:c.region.id,polygons:c.intent[0],area_id:assignment==='first'?c.region.area_id:assignment==='second'?c.other.area_id:null});
    await this._update(next,this.newRooms,{action:'analyze'},selected);
  }
  _areaChoices(){
    const floors=new Map((this._data?.floors||[]).map(f=>[f.id,f.name]));
    return [...(this._data?.areas||[]),...this.newRooms.map(r=>({...r,name:`${r.name} (new)`}))]
      .map(a=>({...a,label:a.floor_id&&floors.has(a.floor_id)?`${a.name} · ${floors.get(a.floor_id)}`:a.name}))
      .sort((a,b)=>a.label.localeCompare(b.label));
  }
  _areaName(id){return !id?'Unassigned':this._areaChoices().find(a=>a.id===id)?.label||'Missing Area';}
  _roomName(r){return `Room ${this._activeRooms().indexOf(r)+1} · ${this._areaName(r.area_id)}`;}
  _issueName(issue){
    const i=issue.number;
    return `${issue.kind==='overlap'?'Overlap':'Void'} ${i}`;
  }
  _picker(item,isIssue){
    const choices=this._areaChoices(),select=document.createElement('select');
    select.setAttribute('aria-label',`Assign ${isIssue?this._issueName(item):this._roomName(item)}`);
    if(isIssue){
      const separator=option(':divider','──────── Unused Home Assistant Areas ────────');separator.disabled=true;
      const active=this._activeRooms(),suggested=item.rooms.map(id=>active.find(r=>r.id===id)).filter(Boolean);
      select.append(option('','Choose a destination…'),...suggested.map(r=>option(`r:${r.id}`,item.kind==='overlap'?
        `${this._roomName(r)}${r.area_id?'':' (Area needed to publish)'}`:this._areaName(r.area_id))),
        separator,...choices.filter(a=>item.areas.includes(a.id)).map(a=>option(`a:${a.id}`,a.label)));
    }else{
      select.append(option('','Unassigned'),...choices.map(a=>option(`a:${a.id}`,a.label)));
      select.value=item.area_id?`a:${item.area_id}`:'';
    }
    select.append(option(':new','+ Create New Room'));
    select.disabled=!this._editable()||Boolean(this.mode||this.review||this.pending);
    select.onchange=()=>{
      const value=select.value;this.selected=item.id;
      if(value===':new'){
        this.areaIntent={id:item.id,isIssue};this.q('name').value='';
        this.q('floor').replaceChildren(option('','No floor'),...(this._data.floors||[]).map(f=>option(f.id,f.name)));
        this._render();this.q('newroom').showModal();this.q('name').focus();return;
      }
      if(isIssue&&value)void this._resolve(item.id,value,this.newRooms);
      else if(!isIssue)void this._assign(item.id,value.slice(2)||null,this.newRooms);
    };
    return select;
  }
  async _assign(id,area_id,plans){
    await this._update(this.regions.map(r=>r.id===id?{...r,area_id}:r),plans,{action:'analyze'},id);
  }
  async _resolve(id,value,plans){
    const isRoom=value.startsWith('r:'),target=value.slice(2),newId=uid('region');
    await this._update(this.regions,plans,{action:'resolve',issue:id,
      ...(isRoom?{target_region:target}:{target_area:target,new_id:newId})},isRoom?target:newId);
  }
  async _addArea(){
    const intent=this.areaIntent,name=this.q('name').value.trim(),floor_id=this.q('floor').value||null;
    if(!intent||!name)return;
    if([...this._data.areas,...this.newRooms].some(a=>a.name.toLocaleLowerCase()===name.toLocaleLowerCase())){
      this.q('name').setCustomValidity('An Area with that name already exists.');
      this.q('name').reportValidity();this.q('name').setCustomValidity('');return;
    }
    const id=uid('new'),plans=[...this.newRooms,{id,name,floor_id}];this.q('newroom').close();
    if(intent.isIssue)await this._resolve(intent.id,`a:${id}`,plans);else await this._assign(intent.id,id,plans);
  }
  _call(command,regions,new_rooms,extra={}){
    return this._hass.callWS({type:`vacuum_manager/room_layout/${command}`,signature:this._data.signature,
      footprint:this._source.identity,revision:this._data.layout?.revision||0,regions:draftRegions(regions),new_rooms,replace_layout:this.replaceLayout,...extra});
  }
  async _perform(task,readOnly=false){
    if(!this._editable()&&!(readOnly&&this._source&&!this._busy&&!this._loading&&!this._needsRefresh))return;
    const gen=this._generation;this._busy=true;this._render();
    try{const commit=await task();if(gen===this._generation)commit();}
    catch(err){if(gen===this._generation)this._setStatus(err.message||'The room edit could not be verified.',true);}
    finally{if(gen===this._generation){this._busy=false;this._render();}}
  }
  async _update(regions,plans,args,selected){
    await this._perform(async()=>{
      const overlap=args.action==='resolve'&&this.issues.some(i=>i.id===args.issue&&i.kind==='overlap');
      const result=await this._call('draft',regions,plans,args);
      return ()=>{
        this._snapshot();this.regions=result.regions;this.issues=result.issues;this.canPublish=result.can_publish;
        const active=this._activeRooms();
        this.newRooms=plans.filter(p=>active.some(r=>r.area_id===p.id));
        this.selected=active.some(r=>r.id===selected)?selected:this.issues[0]?.id||active[0]?.id;
        this._cancel();
        const traced=args.action==='trace'&&this._chosen();
        const winner=overlap&&this._chosen();
        this._setStatus(traced&&!traced.area_id?'Assign this room in Selected on map to include all traversable patches inside its outline at once.':
          winner?(winner.area_id?`Overlap assigned to ${this._roomName(winner)} in the draft.`:
            'Overlap cleared. Assign a Home Assistant Area to the selected room before publishing.'):
          args.action==='division_apply'?'Robot division applied to the draft only. Use Undo edit to revert or Review layout to publish.':
          args.action==='native_adopt'?'Native outline applied to the draft. The Area assignment was kept. Review coverage or use Undo edit.':
          args.action==='surface_apply'?'Surface alignment applied to the draft. Use Undo edit to revert it or Review layout to publish.':
          'Draft updated. No Home Assistant Areas or robot settings were changed.');
      };
    });
  }
  _showNativeLayer(active){
    for(const id of ['native-step','native-pick','native-block','division-pick']){
      if(id!==active)this.q(id).value='';
    }
  }
  async _inspectNative(plan=false){
    if(plan)return this._reviewDivisions();
    this._native=null;
    await this._perform(async()=>{
      const result=await this._hass.callWS({type:'vacuum_manager/room_layout/native_links'});
      return ()=>{this._native=result;this._setStatus('Checked the cached robot map. Nothing was written.');};
    },true);
  }
  async _reviewDivisions(afterEdit=false){
    if(!this._editable()||!this.canPublish||this.mode||this.pending||this.review)return;
    this._division=null;
    await this._perform(async()=>{
      const binding={regions:this.regions,plans:this.newRooms,signature:this._data.signature,
        footprint:this._source.identity,revision:this._data.layout?.revision||0};
      const data=await this._call('draft',this.regions,this.newRooms,{action:'division_review'});
      return ()=>{
        this._division={binding,data};
        this._showNativeLayer('division-pick');
        if(!afterEdit)this._setStatus('Compared the editor layout with the cached robot map. Nothing was written.');
      };
    });
  }
  _currentDivision(){
    const review=this._division,b=review?.binding;
    if(!b||this.stale||this._needsRefresh||this.mode||this.pending||this.review||!this.q('native-links').open||
      b.regions!==this.regions||b.plans!==this.newRooms||b.signature!==this._data?.signature||
      b.footprint!==this._source?.identity||b.revision!==(this._data?.layout?.revision||0))return null;
    return review.data;
  }
  _divisionChoice(){
    const data=this._currentDivision();
    if(!data)return null;
    const id=this.q('division-pick').value;
    return data.suggestions.find(s=>s.id===id&&!this._keptDivisions?.has(id));
  }
  _keepDivision(){
    const pick=this._divisionChoice();
    if(!pick||!this._editable())return;
    (this._keptDivisions??=new Set()).add(pick.id);
    this.q('division-pick').value='';
    this._setStatus('Kept the drawn division for this review. The preview still plans toward that boundary.');
    this._render();
  }
  async _applyDivision(){
    const pick=this._divisionChoice();
    if(!pick||!this._editable())return;
    const prior=this.regions,gen=this._generation;
    await this._update(prior,this.newRooms,{action:'division_apply',division_choice:pick.id},this.selected);
    if(gen!==this._generation)return;
    if(this.regions!==prior)await this._reviewDivisions(true);
    else {
      // Rejected/stale choices must be requested again before applying.
      this._division=null;
      this._render();
    }
  }
  _nativeOutline(){
    const data=this._native;
    if(!data||!this.q('native-links').open||this._needsRefresh||data.footprint!==this._source?.identity||
      data.signature!==this._data?.signature||data.revision!==(this._data?.layout?.revision||0))return null;
    const id=this.q('native-pick').value;
    return data.segments.find(row=>String(row.id)===id&&row.polygons.length)||null;
  }
  async _adoptNative(){
    const room=this._chosen(),outline=this._nativeOutline();
    if(!room||!outline||!this._editable()||this.replaceLayout||this.mode||this.review||this.pending)return;
    if(!window.confirm(`Use native segment ${outline.id} as the outline for ${this._roomName(room)}? The draft keeps its Area assignment. Nothing is written to the robot.`))return;
    await this._update(this.regions,this.newRooms,{action:'native_adopt',first:room.id,
      native_segment:outline.id,native_outline_key:outline.outline_key},room.id);
  }
  _nativePlanStep(){
    const plan=this._currentDivision()?.boundary_plan;
    if(!plan)return null;
    const value=this.q('native-step').value;
    return value!==''?plan.steps[Number(value)]||null:null;
  }
  _renderDivision(data,editBlocked){
    const section=this.q('division-choices'),picker=this.q('division-pick');
    section.hidden=!data;
    if(!data)return;
    const options=data.suggestions.filter(s=>!this._keptDivisions?.has(s.id));
    const stamp=options.map(s=>s.id).join(':');
    if(picker._rendered!==data||picker._stamp!==stamp){
      const old=picker.value;
      picker._rendered=data;picker._stamp=stamp;
      picker.replaceChildren(option('','Choose a division…'),...options.map((s,i)=>option(s.id,`${i+1}. ${s.from_name} → ${s.to_name}`)));
      if(options.some(s=>s.id===old))picker.value=old;
      else if(options.length===1&&!this.q('native-step').value&&!this.q('native-block').value&&!this.q('native-pick').value)picker.value=options[0].id;
    }
    const selected=this._divisionChoice(),kept=data.suggestions.length-options.length;
    this.q('division-pick-label').hidden=!options.length;
    this.q('division-summary').textContent=(options.length?`${options.length} nearby robot divider alternative(s). The drawn layout stays the default.`:
      'No unreviewed local divider alternative. The preview still follows the drawn layout.')+
      (kept?` ${kept} kept as drawn in this session.`:'')+(data.suggestions_limited?' The suggestion search reached its limit.':'');
    this.q('division-detail').hidden=!selected;
    this.q('division-detail').textContent=selected?`White dashed: drawn division. Magenta: robot division. Orange shading: only the floor that would move from ${selected.from_name} to ${selected.to_name}.`:'';
    picker.disabled=editBlocked;
    for(const id of ['division-keep','division-use']){
      this.q(id).hidden=!selected;this.q(id).disabled=editBlocked;
    }
    this.q('division-reset').hidden=!kept;this.q('division-reset').disabled=editBlocked;
  }
  _renderNativePlan(data,editBlocked){
    const button=this.q('plan-native');
    button.disabled=editBlocked||!this.canPublish||Boolean(this.review);
    button.title=this.canPublish?'':'Resolve coverage and assign all traversable floor before comparing divisions.';
    const plan=data?.boundary_plan,panel=this.q('native-plan'),picker=this.q('native-step'),block=this.q('native-block');
    panel.hidden=!plan;
    if(panel.hidden)return;
    picker.disabled=block.disabled=editBlocked;
    if(picker._rendered!==plan){
      picker._rendered=plan;
      const ref=id=>id===null?'Unsegmented floor':/^\d+$/.test(id)?`segment ${id}`:`preview part ${id}`;
      picker.replaceChildren(option('','Choose a step…'),...plan.steps.map((step,i)=>option(String(i),
        step.kind==='split'?`${i+1}. Split ${ref(step.inputs[0])}: ${step.groups.map(g=>g.join(' + ')).join(' | ')}${step.grid_equivalent?' (same floor-cell assignments)':''}${step.island_assumption?' (islands: simulation only)':''}`:
          `${i+1}. ${step.temporary?'Temporary merge':'Merge'} ${step.inputs.map(ref).join(' and ')} → ${step.groups[0].join(' + ')}${step.island_assumption?' (islands: simulation only)':''}`)));
      const row=text=>{const li=document.createElement('li');li.textContent=text;return li;};
      this.q('native-plan-inventory').replaceChildren(...(plan.inventory||[]).map(entry=>row(
        `Robot segment ${entry.segment}: ${entry.areas.join(', ')||'No Area overlap'}${entry.components>1?` · ${entry.components} separated components`:''}${entry.protected?' (already matches; protected)':''}.`)));
      const blockers=plan.blockers||[];
      this.q('native-plan-blocker-box').hidden=!blockers.length;
      block.replaceChildren(option('','Choose a piece…'),...blockers.flatMap((entry,i)=>entry.polygons?.length?
        [option(String(i),`${ref(entry.segment)} (${entry.areas.join(', ')||'unassigned'})`)]:[]));
      this.q('native-block-label').hidden=block.options.length<=1;
      this.q('native-plan-blockers').replaceChildren(...blockers.map(entry=>{
        const checks=entry.checks.map(({reason,count,cell})=>{
          const where=cell?` Example: grid column ${cell.column}, row ${cell.row} (from top left).`:'';
          return `${PLAN_CHECKS[reason]||'No verified edit.'}${where}${count>1?` (${count} candidates)`:''}`;
        });
        return row(`${ref(entry.segment)} (${entry.areas.join(', ')||'unassigned'}): ${checks.join(' ')}`);
      }));
    }
    this.q('native-step-label').hidden=!plan.steps.length;
    this.q('native-plan-summary').textContent=`${plan.robot_count} current robot segments; ${plan.target_count} ${this.dirty?'draft':'Home Assistant'} Areas; ${plan.projected_count} after ${plan.steps.length} simulated edit(s). `+
      (plan.status==='matches'?'The robot already matches one-to-one.':plan.status==='planned'?'The simulation reaches one segment per Area and preserves intended floor-cell assignments.':
        `No complete match is planned. ${plan.unplanned.length?'Unresolved Areas: '+plan.unplanned.join(', ')+'. ':''}`)+
      (plan.unsegmented?' Some traversable floor has no native segment.':'')+
      (plan.island_assumptions?' One or more steps assume how detached floor would keep its label; firmware behavior is unverified.':'')+
      (plan.limited?' The preview reached its planning limit.':'')+
      ' Preview only. No edits sent. Later steps must be recalculated from the robot’s actual map.';
  }
  _renderNative(editBlocked,chosen){
    this.q('check-native').disabled=!this._source||this._loading||this._busy||this._needsRefresh;
    const out=this.q('native-results'),pick=this.q('native-pick'),data=this._native;
    if(out._rendered!==data){
      out._rendered=data;out.replaceChildren();pick.replaceChildren(option('','Choose a segment…'));
      if(data){
        for(const segment of data.segments){
          const label=`Robot segment ${segment.id}`;
          if(segment.polygons.length)pick.append(option(String(segment.id),label));
        }
        for(const link of data.links){
          const row=document.createElement('li');
          const route=link.segments.length?`native segment${link.segments.length===1?'':'s'} ${link.segments.join(', ')}`:
            'no exact native match (try Preview plan for zones)';
          row.textContent=`${link.name}: ${route}. ${link.phrases.length?`Assist: ${link.phrases.join(' / ')}`:'No unique Assist name or alias.'}`;
          out.append(row);
        }
      }
    }
    const stale=data&&(this._needsRefresh||data.footprint!==this._source?.identity||data.signature!==this._data?.signature||
      data.revision!==(this._data?.layout?.revision||0));
    out.hidden=Boolean(stale)||!data?.links.length;
    this.q('native-summary').textContent=!data?'':stale?'The map or saved revision changed. Refresh the editor and check again.':
      `${data.segments.length} robot segment(s). ${NATIVE_LINK_STATUS[data.publication]||''} ${data.writer_available?'':'No native writer is installed.'}`;
    this.q('native-pick-label').hidden=!data||stale||pick.options.length<=1;
    pick.disabled=this._busy||this._loading||Boolean(this.mode||this.review||this.pending);
    const adopt=this.q('native-adopt');
    adopt.hidden=!this._nativeOutline()||this.stale||this.replaceLayout;
    adopt.disabled=editBlocked||!chosen;
    const division=this._currentDivision();
    this._renderDivision(division,editBlocked);
    this._renderNativePlan(division,editBlocked);
  }
  async _previewNative(){
    if(!this.review||!this._publishable())return;
    await this._perform(async()=>{
      const result=await this._call('draft',this.regions,this.newRooms,{action:'native_preview'});
      return ()=>{
        const op=result.operation;
        const plan=op?.kind==='split'?`Split native room ${op.segment}.`:op?.kind==='merge'?`Merge native rooms ${op.segments.join(' and ')}.`:
          (SYNC_MESSAGES[result.status]||'No verified native edit.');
        this._setStatus(`Native preview: ${plan}${!result.writer_available&&result.status!=='synced'?' No native writer is available for this connection.':''} Nothing was written.`);
      };
    });
  }
  async _save(){
    if(!this._publishable()||!this.review)return;
    await this._perform(async()=>{
      const data=await this._call('save',this.regions,this.newRooms,{sync_native:this.q('sync-native').checked});
      return ()=>{
        this._data={...this._data,...data};this._native=null;
        const saved=new Map(data.layout.regions.map(r=>[r.id,r]));
        this.regions=this.regions.filter(r=>saved.has(r.id)).map(r=>({...r,area_id:saved.get(r.id).area_id}));this.newRooms=[];
        this.issues=[];this.canPublish=true;this.dirty=false;this.replaceLayout=false;this.undo=[];this._cancel();
        this._setStatus(`Layout revision ${data.layout.revision} saved in Home Assistant. ${SYNC_MESSAGES[data.layout.native_sync]||''}`,data.layout.native_sync==='unconfirmed');
      };
    });
  }
  _path(polygons,color,opacity,selected){
    const el=svg('path');el.setAttribute('d',pathOf(polygons));el.setAttribute('fill-rule','evenodd');
    el.setAttribute('fill',color);el.setAttribute('fill-opacity',opacity);el.setAttribute('stroke',selected?'#fff':color);
    el.setAttribute('stroke-width',selected?'3':'2');el.setAttribute('vector-effect','non-scaling-stroke');return el;
  }
  _label(polygons,label,layer,ratio){
    const ring=polygons[0]?.[0];if(!ring?.length)return;
    const span=Math.min(...this._size),center=ring.length<1600?roomLabelPoint(ring):ring[0],text=svg('text');
    for(const [k,v] of Object.entries({x:center.x,y:center.y,'font-size':span*ratio,fill:'white',stroke:'#202020',
      'stroke-width':span*.005,'paint-order':'stroke','text-anchor':'middle','pointer-events':'none'}))text.setAttribute(k,v);
    text.textContent=label;layer.append(text);
  }
  _surfaceLine(points,color,width,dashed,id){
    const line=svg('polyline');
    for(const [k,v] of Object.entries({points:points.map(tuple).join(' '),fill:'none',stroke:color,
      'stroke-width':width,'stroke-linecap':'round','stroke-linejoin':'round','vector-effect':'non-scaling-stroke',
      'pointer-events':id?'stroke':'none'}))line.setAttribute(k,v);
    if(dashed)line.setAttribute('stroke-dasharray','6 4');
    if(id){line.dataset.surface=id;line.style.cursor='pointer';}
    return line;
  }
  _draw(){
    const floor=this.q('footprint'),rooms=this.q('regions'),issues=this.q('issues'),sketch=this.q('sketch');
    const surfaces=this.q('surface');
    for(const layer of [floor,rooms,issues,surfaces,sketch])layer.replaceChildren();
    if(!this._size||!this._source)return;
    const rim=this._path(this._source.outline,'#42bdab',0,false);
    rim.setAttribute('stroke-dasharray','3 3');floor.append(rim);
    const selected=this._chosen(),parts=this.pending?.parts;
    const outlines=this.pending?.intent||(selected?.intent?[selected.intent]:[]);
    for(const [i,outline] of outlines.entries()){
      const boundary=this._path(outline,parts?COLORS[i%COLORS.length]:'#fff',0,false);
      boundary.setAttribute('stroke-dasharray','5 4');sketch.append(boundary);
    }
    const regions=parts?parts.map((polygons,i)=>({polygons,id:`piece${i}`})):this._activeRooms();
    for(const [i,r] of regions.entries()){
      if(!r.polygons.length)continue;
      const el=this._path(r.polygons,COLORS[i%COLORS.length],parts||r.id===this.selected?'.52':'.30',r.id===this.selected);
      el.dataset.region=r.id;rooms.append(el);
      this._label(r.polygons,parts?`Piece ${i+1}`:String(i+1),rooms,.04);
    }
    if(!this.mode&&!this.review)for(const issue of this.issues){
      const selected=this.selected===issue.id;
      const el=this._path(issue.polygons,ISSUE_COLORS[issue.kind],selected?'.63':'.38',selected);
      if(issue.kind==='overlap')el.setAttribute('pointer-events','fill');
      el.dataset.issue=issue.id;issues.append(el);this._label(issue.polygons,this._issueName(issue),issues,.028);
    }
    if(this.pending?.kind==='surface'){
      const {hint,changed}=this.pending,{current,edge,line}=hint;
      surfaces.append(this._surfaceLine(current,'white',3,true));
      if(edge?.length)surfaces.append(this._surfaceLine(edge,'#ff79da',3,true));
      if(!changed&&line?.length)surfaces.append(this._surfaceLine(line,'#173741',7,false),this._surfaceLine(line,SURFACE_COLOR,4,false));
    }else if(!this._loading&&!this.mode&&!this.review&&!this.pending&&!this._needsRefresh){
      for(const hint of this.surfaceHints){
        const pickedEdge=this.surfaceContext?.picked&&hint.edge?.length;
        const points=pickedEdge?hint.edge:hint.current;
        surfaces.append(this._surfaceLine(points,'transparent',14,false,hint.target||hint.id),
          this._surfaceLine(points,pickedEdge?'#ff79da':SURFACE_COLOR,4,true));
      }
    }
    const native=!this.mode&&!this.review&&!this.pending&&this._nativeOutline();
    if(native){
      const preview=this._path(native.polygons,'#ff79da',.25,false);
      preview.setAttribute('stroke-dasharray','6 4');sketch.append(preview);
    }
    const comparison=this._currentDivision();
    const unresolved=comparison?this.q('native-block').value:'';
    if(unresolved!==''){
      const patch=comparison.boundary_plan.blockers[Number(unresolved)]?.polygons;
      if(patch?.length){
        const edge=this._path(patch,'#ee853b',.32,false);
        edge.setAttribute('pointer-events','none');sketch.append(edge);
      }
    }
    const choice=this._divisionChoice();
    if(choice){
      const patch=this._path(choice.patch,'#ee853b',.58,false);
      patch.setAttribute('stroke','none');patch.setAttribute('pointer-events','none');sketch.append(patch);
      for(const line of choice.drawn)sketch.append(this._surfaceLine(line,'white',4,true));
      for(const line of choice.robot)sketch.append(this._surfaceLine(line,'#ff79da',4,false));
    }
    const boundaryStep=!this.mode&&!this.review&&!this.pending&&this._nativePlanStep();
    if(boundaryStep){
      for(const line of boundaryStep.lines){
        sketch.append(this._surfaceLine(line,boundaryStep.kind==='split'?'#52e4ff':'#ff79da',4,true));
      }
    }
    if(this.points.length&&!parts&&!this.pending?.ready){
      const line=svg('polyline');line.setAttribute('points',this.points.map(tuple).join(' '));line.setAttribute('fill','none');
      line.setAttribute('stroke','#fff');line.setAttribute('stroke-width','3');line.setAttribute('vector-effect','non-scaling-stroke');
      line.setAttribute('stroke-dasharray','5 3');sketch.append(line);
      if(this.pending?.kind==='surface')for(const p of this.points){
        const dot=svg('circle');dot.setAttribute('cx',p.x);dot.setAttribute('cy',p.y);
        dot.setAttribute('r',Math.min(...this._size)*.009);dot.setAttribute('fill','white');dot.setAttribute('stroke','#173741');sketch.append(dot);
      }
    }
  }
  _row(item,isIssue){
    const row=document.createElement('div'),button=document.createElement('button'),swatch=document.createElement('span');
    row.className='row';row.dataset.selected=String(this.selected===item.id);if(isIssue)row.dataset.kind=item.kind;
    button.type='button';button.setAttribute('aria-pressed',row.dataset.selected);swatch.className='swatch';
    swatch.style.background=isIssue?ISSUE_COLORS[item.kind]:COLORS[this._activeRooms().indexOf(item)%COLORS.length];
    swatch.setAttribute('aria-hidden','true');
    button.append(swatch,isIssue?this._issueName(item):this._roomName(item));
    button.disabled=!this._editable()||Boolean(this.review||this.pending||this.mode&&(isIssue||this.mode!=='merge'));
    button.onclick=()=>{if(this.mode==='merge')void this._merge(item.id);else{this.selected=item.id;this._render();this.q('inspector').querySelector('select')?.focus();}};
    row.append(button,this._picker(item,isIssue));return row;
  }
  _render(){
    if(this._robotWorkspace!==undefined){
      for(const id of ['robot-top','robot-bottom'])this.q(id).hidden=!this._robotWorkspace;
      for(const id of ['published-top','published-bottom'])this.q(id).hidden=this._robotWorkspace;
      this.q('workspace-toggle').disabled=this._busy||this._loading;
      this.q('workspace-toggle').textContent=this._robotWorkspace?'Open published layout tools':'Back to robot-map draft';
      this.q('workspace-help').textContent=this._robotWorkspace?
        'Edit a separate draft from the cached Roborock map. Saving here does not change Home Assistant Areas, the published layout, cleaning, or the robot map.':
        'Published layout tools work separately from the robot-map draft. Changes here do not carry into that draft.';
      if(this._robotWorkspace){this._renderRobot();return;}
    }
    const blocked=!this._editable(),editBlocked=blocked||Boolean(this.mode||this.review||this.pending);
    const active=this._activeRooms(),chosen=this._chosen(),issue=this._issue();
    this.q('change').hidden=!this.pending;
    for(const el of this.q('changeform').querySelectorAll('button, select'))el.disabled=this._busy;
    const surfaceChange=this.pending?.kind==='surface'?this.pending:null;
    this.q('surfacesettings').hidden=!surfaceChange;
    if(surfaceChange){
      const c=surfaceChange,manual=c.context.manual,need=this._surfacePointCount(c),marked=this.points.length;
      this.q('surfaceshape').options[0].hidden=Boolean(manual);
      this.q('surfaceshape').value=c.shape;this.q('surfacecorners').value=String(c.corners);
      this.q('cornerlabel').hidden=c.shape!=='angled';
      const refit=this.q('refitsurface');refit.disabled=blocked||Boolean(manual&&marked!==need);
      this.q('undoanchor').hidden=!manual;this.q('undoanchor').disabled=blocked||!marked;
      this.q('applychange').disabled=blocked||c.changed||!c.hint.id||Boolean(manual&&!c.ready);
      this.q('fitstate').textContent=c.error||(manual&&marked!==need?
        `${marked}/${need} points. Mark ${c.shape==='curve'?'start, curve control (pull the curve toward this point), and end':'start, '+(c.shape==='angled'?'each corner in order, and ':'')+'end'} near the highlighted seam.`:
        c.changed?'Select Preview fit to verify this shape.':c.hint.reason||
        (c.hint.id?`${c.hint.shape==='angled'?`Angled · ${c.hint.line.length-2} corner(s)`:c.hint.shape==='curve'?'Curve':'Straight · 1 segment'}. Verified for this draft.`:'Select Preview fit to verify this shape.'));
    }
    this.q('map').toggleAttribute('hidden',!this._size);this.q('map').dataset.drawing=String(['trace','retrace','divide','surface-pick','surface-seam'].includes(this.mode)||surfaceChange?.context.manual===true);
    for(const id of ['trace','retrace','divide','merge']){
      this.q(id).disabled=editBlocked||(id!=='trace'&&(!chosen||id==='merge'&&active.length<2));
      this.q(id).setAttribute('aria-pressed',String(this.mode===id));
    }
    const find=this.q('findsurface'),options=this.q('surfacechoices');
    find.disabled=editBlocked||!this.canPublish||!this._source?.surfaceId;
    this.q('picksurface').disabled=find.disabled;
    this.q('drawsurface').disabled=editBlocked||!this.canPublish;
    const surfaceState=this.q('surfacestate');
    surfaceState.hidden=!this._source||Boolean(this._source.surfaceId);
    surfaceState.textContent='This cached map has no usable carpet scan. Use Draw alignment to mark a boundary yourself.';
    find.title=!this._source?.surfaceId?'No supported surface scan in the cached map.':
      !this.canPublish?'Resolve coverage issues before aligning a boundary.':'Look for carpet transitions near shared room boundaries.';
    options.replaceChildren();options.hidden=editBlocked||!this.surfaceHints.length;
    if(!options.hidden)for(const [i,hint] of this.surfaceHints.entries()){
      const b=document.createElement('button');b.type='button';
      const action=this.surfaceContext?.manual?'Draw on':this.surfaceContext?.picked?`Preview match ${i+1}:`:'Preview:';
      b.textContent=`${action} ${hint.rooms.map(id=>this._roomName(active.find(r=>r.id===id))).join(' / ')}`;
      b.onclick=()=>this._offerSurface(hint);options.append(b);
    }
    this.q('finish').hidden=!['trace','retrace'].includes(this.mode);this.q('finish').disabled=blocked||this.points.length<3;
    this.q('vertex').hidden=!['trace','retrace','divide'].includes(this.mode);this.q('vertex').disabled=blocked||!this.points.length||Boolean(this.pending);
    this.q('replace').hidden=!this.stale||!this._source;this.q('replace').disabled=this._busy||this._loading;
    this.q('cancel').hidden=!this.mode&&!this.review;this.q('cancel').disabled=this._busy;
    this.q('undo').disabled=blocked||!this.undo.length;
    this.q('refresh').disabled=this._loading||this._busy||Boolean(this.mode||this.pending||this.review);
    this.q('reload').disabled=this._loading||this._busy;
    this.q('preview').disabled=!this._publishable();this.q('preview').hidden=Boolean(this.review);
    this.q('save').hidden=!this.review;this.q('save').disabled=!this._publishable();
    const inspector=this.q('inspector'),list=this.q('list'),review=this.q('review');
    inspector.hidden=!chosen&&!issue;inspector.replaceChildren();list.replaceChildren();
    if(chosen||issue)inspector.append(`Selected on map: ${issue?this._issueName(issue):this._roomName(chosen)} `,this._picker(issue||chosen,Boolean(issue)));
    for(const item of this.issues)list.append(this._row(item,true));
    for(const item of active)list.append(this._row(item,false));
    if(!list.childElementCount)list.textContent='No room coverage to display.';
    const overlap=this.issues.filter(i=>i.kind==='overlap').length,voids=this.issues.length-overlap;
    this.q('coverage').textContent=!this._source||this._needsRefresh?'Publish requires a verified robot floor grid.':
      `${overlap} overlap(s), ${voids} void(s). ${this._source.unresolved?`Publish blocked: ${this._source.scan} scan cell(s), ${this._source.unknown} unknown cell(s).`:this.canPublish?'All traversable floor is assigned exactly once.':'Resolve all coverage issues before publishing.'}`;
    review.hidden=!this.review;this.q('native-label').hidden=!this.review;this.q('sync-native').disabled=this._busy;
    this.q('native-preview').hidden=!this.review;this.q('native-preview').disabled=!this._publishable();
    review.textContent=`Review ${active.length} room(s). Publishing will create ${this.newRooms.length} new Home Assistant Area(s), if any. The layout is always saved in Home Assistant. Native sync can attempt one supported boundary edit.${this.replaceLayout?' This replaces the saved layout.':''}`;
    this._renderNative(editBlocked,chosen);
    this._draw();
  }
}

if(!customElements.get('vacuum-manager-room-editor'))customElements.define('vacuum-manager-room-editor',VacuumManagerRoomEditor);

})();
