// Vacuum Manager Room Editor 0.3.35 / build 2799ecaf07d47e71cf15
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


const ROOM_BUILD = '2799ecaf07d47e71cf15';
const COLORS = ['#0072b2','#e69f00','#009e73','#cc79a7','#d55e00','#56b4e9','#7e67bc','#5c8b33'];
const svg = name => document.createElementNS('http://www.w3.org/2000/svg', name);
const uid = type => `${type}-${Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2,'0')).join('')}`;
const tuple = p => `${p.x},${p.y}`;
const option = (value,label) => new Option(label,value);
const pathOf = polygons => polygons.map(poly=>poly.map(ring=>`M ${ring.map(tuple).join(' L ')} Z`).join(' ')).join(' ');
const internalNumber = id => Number(id.match(/^(?:robot|zone)-(\d{1,12})$/)?.[1])||0;
const FIRST_EDIT_CHECKS = {
  grid_detached_unresolved:'Grid preview blocked: at least one detached piece cannot be kept whole with its published Space',
  joined_crosses_outside_segment:'The joined stroke crosses floor outside the selected native segment',
  joined_touches_other_floor:'The joined stroke crosses a component that is not shared by both intended Spaces',
  joined_rounding_changes_components:'Rounding changes which connected floor components the joined stroke crosses',
  seam_extraction_failed:'The geometry engine could not extract a divider from the published boundaries',
  finite_piece_count:'The finite stroke did not separate the connected floor',
  ambiguous_floor_side:'A resulting floor piece could not be grouped unambiguously on one side of the finite stroke',
  joined_sides_conflict:'The crossed components disagree about which Space belongs on each side',
  stroke_crosses_outside_segment:'The stroke crosses floor outside the selected native segment',
  detached_floor:'This merge would involve disconnected floor pieces and was not modeled',
  detached_owner_unresolved:'A detached piece could not be assigned to one output from published ownership alone',
  stroke_touches_detached:'The finite stroke also touches detached floor; that piece is not verified',
  no_divider_within_component:'No published divider crosses a connected piece of this segment',
  component_search_limit:'The connected-component search reached its limit',
  no_boundary_inside:'No published divider lies inside this segment',
  no_adjacent_unmatched:'No adjacent unmatched segment shares an edge',
  no_straight_transition:'No straight published transition was found inside this segment',
  crosses_area:'The line would cut through a published Space',
  not_two_pieces:'The line does not divide the segment into two pieces',
  multi_span_cut:'The line crosses too many separate floor pieces',
  disconnected_cut:'The intended sides do not share one continuous straight edge',
  invalid_coordinates:'The endpoints are outside the usable coordinate range after rounding',
  rounding_changes_cut:'Rounding changes how the segment splits',
  rounding_moves_boundary:'The rounded line moves the published boundary',
  finite_line_does_not_split:'The two finite endpoints do not reproduce the published cut',
  grid_tie:'The line passes through an ambiguous floor-cell centre',
  grid_changed:'Rounding puts a floor-cell centre on the wrong side',
  no_floor_cell:'One side has no traversable floor-cell centre',
  partial_cell:'The rounded line moves a partly traversable floor cell',
  merge_removes_published_edge:'The shared edge includes a divider that must be kept',
  merge_no_followup:'No exact follow-up divide was found after this proposed merge',
  incomplete_target:'The published Spaces do not cover this proposed merge exactly',
  geometry_check_failed:'The geometry could not be verified',
  search_limit:'The divide search reached its limit',
  grid_limit:'The floor-grid check reached its limit',
  merge_search_limit:'The merge search reached its limit',
  unsegmented:'This floor has no current Roborock segment ID',
};
const STROKE_STEPS = {
  joined_components:'checking which connected floor components the joined stroke crosses',
  joined_coverage:'verifying full floor coverage after joining the checked sides',
  published_side_grouping:'grouping the cut floor pieces by side',
  published_grid:'checking the unrounded stroke against published floor-cell owners',
  rounded_coverage:'verifying that the rounded cut covers the source floor exactly once',
  rounded_side_grouping:'grouping the floor pieces by side after rounding',
  scope_boundary:'checking that the stroke stays within the selected segment',
  published_split:'splitting the connected floor with the published stroke',
  published_ownership:'checking published Space ownership',
  published_coverage:'checking published floor coverage',
  round_endpoints:'converting the endpoints to robot coordinates',
  rounded_split:'splitting the connected floor after rounding',
  rounded_comparison:'comparing the rounded split with the published split',
  floor_grid:'checking floor-grid cells',
  detached_projection:'checking detached floor ownership',
  projected_coverage:'checking projected floor coverage',
  whole_space_comparison:'comparing the result with whole published Spaces',
};
const matchesSize = (a,b) => Array.isArray(a)&&a[0]===b[0]&&a[1]===b[1];

async function withNativeReadDeadline(read){
  let timer;
  try{
    return await Promise.race([read(),new Promise((_,reject)=>{
      timer=setTimeout(()=>reject(new Error('No response from Home Assistant within 35 seconds.')),35000);
    })]);
  }finally{clearTimeout(timer);}
}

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
        .row select,#recovery-preview select{max-width:100%}
        #status[data-error=true],#native-diag-status[data-error=true],#native-check-status[data-error=true]{color:var(--error-color)}
        .muted{color:var(--secondary-text-color)}
        dialog{max-width:min(440px,85vw);background:var(--card-background-color);color:var(--primary-text-color);border:1px solid var(--divider-color);border-radius:12px;padding:20px}
        dialog::backdrop{background:#0007}dialog label{display:grid;gap:4px;margin:10px 0}
        #review,#robot-review{padding:10px;border:1px solid var(--primary-color);border-radius:7px;margin:10px 0}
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
            <button id="robot-assign_detached">Assign detached piece</button>
            <button id="robot-undo">Undo</button><button id="robot-save" class="primary">Save draft</button>
            <button id="robot-refresh">Refresh map</button><button id="robot-reload">Reload saved draft</button>
          </div>
          <p id="robot-summary" class="muted"></p>
        </div>
        <svg id="map" aria-label="Map showing the verified footprint, draft rooms, and boundary previews" viewBox="0 0 1 1">
          <image preserveAspectRatio="none"/><g id="footprint" pointer-events="none"/><g id="regions"/><g id="sketch" pointer-events="none"/>
        </svg>
        <p id="native-overlay-notice" class="muted" hidden></p>
        <section id="witness-panel" aria-labelledby="witness-title" hidden>
          <h2 id="witness-title">One-time first Divide</h2>
          <div class="tools">
            <button type="button" id="witness-mark">Mark detached piece and review cut</button>
            <button type="button" id="witness-send" hidden>Confirm and send one Divide…</button>
          </div>
          <p id="witness-status" role="status" aria-live="polite"></p>
        </section>
        <div id="robot-bottom">
          <section id="robot-review" aria-labelledby="robot-review-title" hidden>
            <h2 id="robot-review-title"></h2><p id="robot-review-detail"></p>
            <div class="tools" id="robot-picks" aria-label="Division choices"></div>
            <button id="robot-apply" class="primary">Apply division</button>
          </section>
          <button id="robot-cancel" hidden>Cancel tool</button>
          <section id="robot-zone-list" aria-label="Draft zones" hidden><h2>Zones</h2><div class="tools" id="robot-zones"></div></section>
        </div>
        <div class="tools" id="stages" hidden>
          <button id="assign-areas" class="primary">Assign Areas</button>
          <button id="edit-divisions" hidden>Back to Divide / Merge</button>
        </div>
        <section id="assignments" aria-labelledby="assign-heading" hidden>
          <h2 id="assign-heading">Area assignments</h2>
          <p id="assign-summary" class="muted"></p>
          <div id="assign-list"></div>
          <button id="review-layout" class="primary">Review saved draft</button>
          <section id="review" aria-labelledby="publish-title" hidden>
            <h2 id="publish-title">Publish layout to Home Assistant</h2>
            <p id="publish-summary"></p>
            <button id="publish-layout" class="primary">Publish layout locally</button>
            <button id="cancel-review">Back to assignments</button>
          </section>
        </section>
        <section id="native-diagnostics" aria-labelledby="native-diag-heading" hidden>
          <h2 id="native-diag-heading">Native Map Diagnostics</h2>
          <p>Inspect the active Roborock map and room table without saving a draft, publishing, or editing the robot. A matching layout is not required.</p>
          <button type="button" id="native-diag-read" aria-describedby="native-diag-status">Read Native Map Diagnostics</button>
          <p id="native-diag-status" role="status" aria-live="polite"></p>
          <div id="native-diag-report" hidden>
            <p id="native-diag-map"></p>
            <h3>Saved references</h3><ul id="native-diag-comparison"></ul>
            <h3>Recorded Divide result</h3>
            <p id="native-diag-receipt"></p>
            <p id="native-diag-divide-evidence" class="muted"></p>
            <section aria-labelledby="recovery-heading">
              <h3 id="recovery-heading">Saved layout recovery preview</h3>
              <p>Viewing this snapshot does not save a draft, publish, or verify the Divide.</p>
              <ul id="recovery-references"></ul>
              <p id="recovery-status" role="status" aria-live="polite"></p>
              <div id="recovery-preview" hidden>
                <div class="tools">
                  <label for="recovery-reference">Saved reference</label><select id="recovery-reference"></select>
                  <label id="recovery-native-label" for="recovery-native">Native segment / Area overlap</label>
                  <select id="recovery-native" aria-describedby="recovery-native-detail"></select>
                  <button type="button" id="recovery-repair-toggle" aria-pressed="false" hidden>Preview coverage repair</button>
                </div>
                <p id="recovery-coverage" role="status" aria-live="polite"></p>
                <p id="recovery-native-detail" class="muted"></p>
                <p id="recovery-repair-note" class="muted" role="status"></p>
                <div id="recovery-repair-review" class="tools" hidden>
                  <label for="recovery-gap">Review gap</label><select id="recovery-gap"></select>
                  <label id="recovery-gap-room-label" for="recovery-gap-room">Preview room</label>
                  <select id="recovery-gap-room" aria-describedby="recovery-gap-detail"></select>
                </div>
                <p id="recovery-gap-detail" class="muted" role="status" hidden></p>
                <div id="recovery-draft-save" hidden>
                  <button type="button" id="recovery-save-repair" aria-describedby="recovery-save-note">Save repair as draft…</button>
                  <p id="recovery-save-note" class="muted"></p>
                </div>
                <p id="recovery-save-status" role="status" aria-live="polite"></p>
                <details id="recovery-sequence" hidden>
                  <summary>Native Divide/Merge sequence (read-only)</summary>
                  <p id="recovery-sequence-summary" role="status"></p>
                  <p class="muted">Uses the saved reference at the time of this read, not unsaved edits.
                    N identifies a current native segment; P identifies a preview fragment, not a future robot ID.
                    No command, room name, Area binding, or stored receipt changes.</p>
                  <ol id="recovery-sequence-steps"></ol>
                  <h4 id="recovery-sequence-blocks-title" hidden>Unresolved geometry</h4>
                  <ul id="recovery-sequence-blocks"></ul>
                  <div id="recovery-sequence-options" class="tools" hidden>
                    <label for="recovery-sequence-overlay">Show on map</label>
                    <select id="recovery-sequence-overlay" aria-describedby="recovery-sequence-note"></select>
                  </div>
                  <p id="recovery-sequence-note" class="muted" aria-live="polite"></p>
                </details>
                <svg id="recovery-map" role="img" aria-label="Saved room outlines, selected native segment and floor coverage on the diagnostic map snapshot" viewBox="0 0 1 1">
                  <image preserveAspectRatio="none"/><g id="recovery-layers" pointer-events="none"/>
                </svg>
                <h4>Saved Area assignments</h4><ol id="recovery-areas"></ol>
              </div>
            </section>
            <h3>Native segments and room names</h3><p id="native-diag-overlap" class="muted"></p>
            <ul id="native-diag-segments"></ul>
          </div>
        </section>
        <section id="native-sync" aria-labelledby="native-heading" hidden>
          <h2 id="native-heading">Native sync check</h2>
          <p>Compare the published layout (not draft changes) with a fresh read of the active Roborock map and room names. Nothing is written or renamed.</p>
          <div class="tools">
            <button type="button" id="native-check" aria-describedby="native-check-status">Check native sync</button>
            <button type="button" id="native-lan-check">Check LAN session</button>
            <button type="button" id="native-lan-rpc" aria-describedby="native-lan-rpc-status">Test LAN RPC</button>
          </div>
          <p id="native-check-status" role="status" aria-live="polite"></p>
          <p id="native-lan-status" class="muted" role="status"></p>
          <p id="native-lan-rpc-status" class="muted" role="status"></p>
          <div class="tools"><button type="button" id="native-divide-test" aria-describedby="native-divide-result">Run one-time live Divide test</button></div>
          <p id="native-divide-result" role="status"></p>
          <div id="native-report" hidden>
            <p id="native-summary" role="status"></p>
            <h3>Published Area names and robot segments</h3><ul id="native-areas"></ul>
            <h3>First boundary edit (read-only)</h3>
            <p id="native-first"></p>
            <button type="button" id="native-show-line" hidden aria-pressed="false">Show candidate edge on map</button>
            <section id="native-split-dry-run" aria-labelledby="native-split-heading" hidden>
              <h3 id="native-split-heading">Native divide dry run (not sent)</h3>
              <p id="native-split-context"></p>
              <pre id="native-split-payload" style="white-space:pre-wrap;overflow-wrap:anywhere" hidden></pre>
              <p id="native-split-note" class="muted" hidden></p>
            </section>
            <h3>Current segment diagnostics</h3><ul id="native-segments"></ul>
            <h3>Full layout simulation</h3><ol id="native-steps"></ol>
            <p id="native-blockers"></p>
          </div>
        </section>
        <dialog id="newroom" aria-labelledby="roomtitle">
          <form id="newform">
            <h2 id="roomtitle">New Room</h2>
            <p>Creates a Home Assistant Area when you publish. No devices or entities will be added.</p>
            <label>Room name<input id="name" maxlength="64" required></label>
            <label>Floor<select id="floor"></select></label>
            <footer><button type="submit" class="primary">Assign in draft</button><button id="closeroom" type="button">Cancel</button></footer>
          </form>
        </dialog>
      </main>`;
    this.regions=[];this.newRooms=[];this.undo=[];this.points=[];this._mounted=false;
    this.q('workspace-help').textContent='Start from the cached Roborock map, edit rooms in the draft, then assign Home Assistant Areas. Draft tools do not change the robot.';
    this._bindRobot();this._render();
  }
  q(id){return this.shadowRoot.getElementById(id);}
  connectedCallback(){this._mounted=true;this._maybeLoad();}
  disconnectedCallback(){
    this._mounted=false;this._generation=(this._generation||0)+1;this._loading=false;this._busy=false;this._started=false;
    if(this._imageUrl)URL.revokeObjectURL(this._imageUrl);
    this._nativeDiagRun=null;this._recoveryApplyRun=null;this.q('native-diag-report').hidden=true;this._clearRecovery();
    this._imageUrl=null;this._source=null;this._data=null;this._size=null;this._catalog=null;this._nativeReport=null;this._lanSession=null;this._lanRpc=null;this._divideTest=null;
  }
  set hass(value){this._hass=value;this._maybeLoad();}
  _maybeLoad(){if(this._mounted&&this._hass&&!this._started&&!this._loading){this._started=true;void this._loadRobot();}}
  _setStatus(text,error=false){const n=this.q('status');n.textContent=text;n.dataset.error=String(error);}
  _bindRobot(){
    this.q('native-check').onclick=()=>this._checkNative();
    this.q('native-diag-read').onclick=()=>this._readNativeDiagnostics();
    this.q('recovery-reference').onchange=()=>{
      if(this._recoveryApplyRun)return;
      this._resetCoverageRepair();this._renderRecovery(true);
    };
    this.q('recovery-save-repair').onclick=()=>this._saveCoverageRepair();
    this.q('recovery-repair-toggle').onclick=()=>{
      if(this._recoveryApplyRun||this._repairPlan()?.state!=='ready')return;
      this._coverageRepair.active=!this._coverageRepair.active;
      this._renderRecovery();
    };
    this.q('recovery-gap').onchange=()=>{
      if(this._recoveryApplyRun)return;
      this._coverageRepair.gap=Number(this.q('recovery-gap').value);
      this._renderRecovery();
    };
    this.q('recovery-gap-room').onchange=()=>{
      const {active,gap,choices}=this._coverageRepair;
      const part=this._repairPlan()?.gaps?.[gap];
      if(this._recoveryApplyRun||!active||!part||part.rooms.length===1)return;
      const value=this.q('recovery-gap-room').value;
      if(value==='')choices.delete(gap);
      else if(this._repairRoomOptions(part).includes(Number(value)))choices.set(gap,Number(value));
      this._renderRecovery();
    };
    this.q('recovery-native').onchange=()=>{
      this.q('recovery-sequence-overlay').value='';this._renderRecovery();
    };
    this.q('recovery-sequence-overlay').onchange=()=>{
      this.q('recovery-native').value='';this._renderRecovery();
    };
    this.q('recovery-sequence').ontoggle=()=>{
      if(!this.q('recovery-sequence').open)this.q('recovery-sequence-overlay').value='';
      this._renderRecovery();
    };
    this.q('native-lan-check').onclick=()=>void this._checkLanSession();
    this.q('native-lan-rpc').onclick=()=>void this._testLanRpc();
    this.q('native-divide-test').onclick=()=>void this._testNativeDivide();
    this.q('native-show-line').onclick=()=>{
      if(!this._canShowNativeLine())return;
      this._nativeTrial=null;
      this._showNativeLine=!this._showNativeLine;this._render();
      if(this._showNativeLine)this.q('map').scrollIntoView?.({block:'nearest'});
    };
    this.q('witness-mark').onclick=()=>this._markWitness();
    this.q('witness-send').onclick=()=>void this._sendWitness();
    this.q('robot-start').onclick=()=>void this._startRobotDraft();
    for(const id of ['divide','merge','assign_detached'])this.q(`robot-${id}`).onclick=()=>this._robotTool(id);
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

    this.q('map').onclick=e=>this._robotMapClick(e);
    this.q('map').onpointermove=e=>{
      if(this.mode!=='divide'||!this.points.length||this._busy)return;
      const p=this._point(e),line=this.q('sketch').querySelector('[data-draw-guide]');
      if(line)line.setAttribute('points',p?`${tuple(this.points[0])} ${tuple(p)}`:'');
    };
    this.q('map').onpointerleave=()=>this.q('sketch').querySelector('[data-draw-guide]')?.setAttribute('points','');
    this.q('assign-areas').onclick=()=>void this._showAssignments();
    this.q('edit-divisions').onclick=()=>{
      if(this._busy||this._loading||this.review)return;
      this.assigning=false;this._setStatus('Select a zone and choose a draft editing tool.');this._render();
    };
    this.q('review-layout').onclick=()=>{
      if(!this._publishable())return;
      this.review=true;this._render();this.q('publish-layout').focus();
    };
    this.q('cancel-review').onclick=()=>{this.review=false;this._render();this.q('review-layout').focus();};
    this.q('publish-layout').onclick=()=>void this._publishRobot();
    this.q('closeroom').onclick=()=>this.q('newroom').close();
    this.q('newroom').onclose=()=>{
      const id=this.areaIntent;this.areaIntent=null;this._render();
      if(id)this.q(`assign-${id}`)?.focus();
    };
    this.q('name').oninput=()=>this.q('name').setCustomValidity('');
    this.q('newform').onsubmit=e=>{e.preventDefault();this._addNewArea();};
  }
  _robotRequest(action,extra={}){
    return this._hass.callWS({type:'vacuum_manager/room_layout/robot_draft',action,...(action!=='get'&&{
      signature:this._data.signature,footprint:this._source.identity,revision:this._data.revision}),...extra});
  }
  async _loadRobot(keep=false){
    if(!this._hass?.user?.is_admin){this._setStatus('A Home Assistant administrator account is required.',true);this._render();return;}
    if(this._busy||this._loading)return;
    const retain=keep&&this.dirty, prior=this._data, fp=this._source;
    this._nativeStatus('native-check-status','');
    this._witnessPreview=null;this._witnessReceipt=null;
    this.review=false;this._nativeReport=null;this._lanSession=null;this._lanRpc=null;this._divideTest=null;this._loading=true;this._setStatus('Loading the cached robot map…');this._render();
    const gen=this._generation=(this._generation||0)+1;
    let url;
    try{
      const data=await this._robotRequest('get');
      if(gen!==this._generation)return;
      if(data.build_id!==ROOM_BUILD)throw new Error('Room editor and backend builds do not match. Reload Home Assistant.');
      const source=data.source;
      if(retain&&(data.signature!==prior?.signature||source.identity!==fp?.identity||data.revision!==prior?.revision||data.published_revision!==prior?.published_revision)){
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
      this._source={identity:source.identity,outline:source.outline,unresolved:source.unresolved};
      this._needsRefresh=false;
      if(!retain){
        this.regions=data.regions;this.newRooms=data.new_rooms||[];this.dirty=false;this.undo=[];
        this.assigning=false;this._catalog=null;
        this.selected=this.regions[0]?.id;
      }
      this.mode=null;this.points=[];this.pending=null;
      this._setStatus(source.unresolved?'Some floor cells are unclassified. Wait for a complete cached map, then refresh.':
        retain?'Unsaved edits kept against the same map and saved revision.':
        data.stale?'The saved draft no longer matches the map or footprint. It has not changed. Open Native Map Diagnostics to inspect the saved outlines and Area assignments.':
        data.revision?'Reopened the saved robot-map draft. Select a zone on the map or in the list.':
        'Select Start from robot map to bring in the robot’s current zones.',Boolean(source.unresolved||data.stale));
    }catch(err){
      if(gen===this._generation){
        this._needsRefresh=true;
        if(!retain){this._size=null;this._source=null;this.regions=[];this.newRooms=[];this.assigning=false;this.dirty=false;this.undo=[];this.pending=null;this.mode=null;this.points=[];}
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
    this.undo.push({regions:this.regions,newRooms:this.newRooms,selected:this.selected,dirty:this.dirty});
    if(this.undo.length>30)this.undo.shift();
  }
  _cancelRobot(status='No draft changes applied.'){
    this.mode=null;this.points=[];this.pending=null;this._setStatus(status);this._render();
  }
  async _startRobotDraft(){
    if(!this._robotReady()||this.assigning||this.mode||this.pending)return;
    if((this.regions.length||this._data.revision)&&!window.confirm('Start fresh from the cached robot map? This replaces the editor’s working draft. Your previous saved draft stays until you save again; the published layout stays active.'))return;
    await this._perform(async()=>{
      const result=await this._robotRequest('start');
      return ()=>{
        this._rememberRobot();this.regions=result.regions;this.newRooms=[];this._catalog=null;this.selected=this.regions[0]?.id;this.dirty=true;
        this._cancelRobot('Seeded from the robot map. Select a zone, then Divide or Merge.');
      };
    });
  }
  _robotTool(kind){
    if(!this._robotReady()||this.assigning||!this._chosen()||this.mode||this.pending)return;
    this.mode=kind;this.points=[];
    this._setStatus(kind==='divide'?'Mark two ends across the selected zone. Extend to its outside edges; it is OK to cross walls or obstacles between the ends.':
      kind==='merge'?'Select the second zone on the map or in the list, then review the merge.':
        `Click inside the detached floor piece to assign it to ${this._zoneCaption(this._chosen())}.`);
    this._render();
  }
  _robotPick(id){
    if(this.mode==='merge'){
      if(id&&id!==this.selected)void this._proposeRobot('merge',{other:id});
      return;
    }
    if(!this.mode&&!this.review&&id&&id!==this.selected){
      this._witnessPreview=null;this.selected=id;this._render();
    }
  }
  _robotMapClick(e){
    if(!this._robotReady()||this.pending||this.review)return;
    const p=this._point(e);if(!p)return;
    if(this.mode==='divide'){
      if(!this.points.length){this.points=[p];this._setStatus('Now mark the other end of the dividing line.');this._render();}
      else void this._proposeRobot('divide',{points:[this.points[0],p].map(v=>[v.x,v.y]),
        new_id:`zone-${Math.max(...this.regions.map(r=>internalNumber(r.id)))+1}`});
    }else if(this.mode==='mark_witness')void this._previewWitness(p);
    else if(this.mode==='assign_detached')void this._proposeRobot('assign_detached',{point:[p.x,p.y]});
    else this._robotPick(e.target.dataset?.region);
  }
  async _proposeRobot(kind,extra){
    if(!this._robotReady()||!this._chosen()||this.pending)return;
    const first=this.selected;
    await this._perform(async()=>{
      const regions=this.regions.map(r=>({...r,area_id:null}));
      const result=await this._robotRequest(kind,{first,regions,...extra});
      return ()=>{
        this.points=[];this.mode=null;
        this.pending={kind,first,other:extra.other,choices:result.choices,choice:0,separate:result.separate_pieces,
          piece:result.piece,segment:result.segment};
        this._setStatus(kind==='divide'?'Review the two sides. Nothing changes until you apply a division.':
          kind==='merge'?'Review the combined zone. Nothing changes until you apply the merge.':
            'Verify the yellow highlight covers the entire piece you want. This only changes the Home Assistant draft.');
      };
    });
  }
  _applyRobot(){
    if(!this._robotReady()||!this.pending)return;
    const {first,other,choices,choice}=this.pending;
    const next=choices[choice].changes;
    this._rememberRobot();
    if(this.pending.kind==='assign_detached'){
      const byId=new Map(next.map(r=>[r.id,r.polygons]));
      this.regions=this.regions.map(r=>byId.has(r.id)?{...r,polygons:byId.get(r.id)}:r);
      this.dirty=true;this._cancelRobot('Detached piece assigned in the draft. Area assignments are unchanged. Save the draft before checking the native sequence.');
      return;
    }
    this.regions=[...this.regions.flatMap(r=>r.id===first?next.slice(0,1):r.id===other?[]:[r]),...next.slice(1)];
    const reassigned=this.undo.at(-1).regions.some(r=>(r.id===first||r.id===other)&&r.area_id);
    this.newRooms=this._usedPlans();
    this.selected=first;this.dirty=true;this._cancelRobot(reassigned?
      'Draft updated. Area assignments were cleared only for rooms changed by this edit.':
      'Draft updated. Undo, save, or assign Areas when ready.');
  }
  async _saveRobot(){
    if(!this._robotReady()||this.mode||this.pending||this.review||!this.dirty||!this.regions.length)return;
    await this._perform(async()=>{
      const saved=await this._robotRequest('save',{regions:this.regions,new_rooms:this._usedPlans()});
      return ()=>{
        this._data={...this._data,revision:saved.revision,published:false};this.regions=saved.regions;this.newRooms=saved.new_rooms||[];this.dirty=false;this.undo=[];
        this._setStatus(`Draft revision ${saved.revision} saved in Home Assistant. The published layout and robot map are unchanged.`);
      };
    });
  }
  _zoneTitle(zone,index){
    return `Zone ${index+1}${zone.id==='robot-unlabeled'?' (unlabeled at import)':''}`;
  }
  _zoneCaption(zone,index=this.regions.indexOf(zone)){
    const title=this._zoneTitle(zone,index), area=this._knownArea(zone.area_id);
    return area?`${title} · ${area.name}`:title;
  }
  _renderRobot(){
    const ready=this._robotReady(), review=this.pending, tools=ready&&!this.mode&&!review&&!this.review;
    const geometry=tools&&!this.assigning;
    const select=this._chosen();
    const notice=this.q('robot-summary');
    notice.textContent=!this._source?'':this._source.unresolved||this._needsRefresh?
      'Coverage is not verified against the current map. Refresh before continuing.':this.regions.length?
      `${this.regions.length} zone${this.regions.length===1?'':'s'} · each point of traversable floor is assigned once · ${this.dirty?'unsaved changes':'draft saved'}`:
      'No active draft. Start with the zones reported by the robot.';
    this.q('robot-start').disabled=!geometry;
    this.q('robot-divide').disabled=!geometry||!select||this.regions.length>=48;
    this.q('robot-merge').disabled=!geometry||!select||this.regions.length<2;
    this.q('robot-assign_detached').disabled=!geometry||!select||this.regions.length<2;
    for(const id of ['divide','merge','assign_detached'])this.q(`robot-${id}`).setAttribute('aria-pressed',String(this.mode===id));
    this.q('robot-undo').disabled=!tools||!this.undo.length;
    this.q('robot-save').disabled=!tools||!this.dirty||!this.regions.length;
    this.q('robot-refresh').disabled=this._loading||this._busy||Boolean(this.mode||review||this.review);
    this.q('robot-reload').disabled=this._loading||this._busy;
    this.q('robot-cancel').hidden=!this.mode&&!review;this.q('robot-cancel').disabled=this._busy;
    this.q('robot-cancel').textContent=review?'Keep current zones':'Cancel tool';
    this.q('robot-review').hidden=!review;
    this.q('robot-apply').disabled=!ready||!review;
    const picks=this.q('robot-picks'), list=this.q('robot-zones');
    picks.replaceChildren();list.replaceChildren();
    if(review?.kind==='assign_detached'){
      this.q('robot-review-title').textContent='Review detached piece assignment';
      this.q('robot-review-detail').textContent=`Assign the yellow piece from Roborock segment N${review.segment} to ${this._zoneCaption(this._chosen())}. `+
        'Existing Area assignments stay attached to their zones. This does not edit the vacuum.';
      this.q('robot-apply').textContent='Assign piece in draft';
    }else if(review){
      this.q('robot-review-title').textContent=review.kind==='divide'?'Review division':'Review merge';
      this.q('robot-review-detail').textContent=review.kind==='merge'?(review.separate?
        'One zone will own all the highlighted pieces. No floor will be added between them.':'The shared divider will be removed in the draft.'):
        review.choices.length>1?'Compare the available lines. The drawn line stays selected unless you choose an alternative.':
        'The line produces two zones, which may each contain more than one piece of floor.';
      if(review.choices.length>1)for(const [index,choice] of review.choices.entries()){
        const button=document.createElement('button');button.type='button';
        button.textContent={drawn:'Drawn line',robot:'Original robot divider'}[choice.id];
        button.setAttribute('aria-pressed',String(review.choice===index));button.disabled=!ready;
        button.onclick=()=>{review.choice=index;this._render();this.q('robot-picks').children[index]?.focus();};picks.append(button);
      }
      this.q('robot-apply').textContent=review.kind==='divide'?'Apply division':'Apply merge';
    }
    for(const [index,zone] of this.regions.entries()){
      const button=document.createElement('button');button.type='button';button.dataset.zoneId=zone.id;
      button.textContent=this._zoneCaption(zone,index);
      button.setAttribute('aria-pressed',String(zone.id===this.selected));
      button.disabled=!ready||Boolean(review||this.review)||this.mode==='divide'||this.mode==='assign_detached'||this.mode==='mark_witness'||this.mode==='merge'&&zone.id===this.selected;
      button.onclick=()=>{this._robotPick(zone.id);(this.assigning?this.q(`assign-${zone.id}`):this.q('robot-zones').children[index])?.focus();};list.append(button);
    }
    this.q('robot-zone-list').hidden=!this.regions.length;
    this.q('map').toggleAttribute('hidden',!this._size);
    this.q('map').dataset.drawing=String(this.mode==='divide'||this.mode==='assign_detached'||this.mode==='mark_witness');
    this._drawRobot();
  }
  _drawRobot(){
    const floor=this.q('footprint'), rooms=this.q('regions'), sketch=this.q('sketch');
    for(const layer of [floor,rooms,sketch])layer.replaceChildren();
    this.q('native-overlay-notice').hidden=true;
    if(!this._size||!this._source)return;
    const rim=this._path(this._source.outline,'#42bdab',0,false);
    if(this._source.unresolved||this._needsRefresh)rim.setAttribute('stroke','#e69f00');
    rim.setAttribute('stroke-dasharray','3 3');floor.append(rim);
    const pending=this.pending, choice=pending?.choices[pending.choice];
    const transfer=pending?.kind==='assign_detached', changed=new Map(transfer?choice.changes.map(r=>[r.id,r.polygons]):[]);
    const selectedNative=this._showNativeLine&&this._canShowNativeLine();
    const trial=this._canInspectNativeGeometry()&&(this._nativeTrial||
      (selectedNative&&this._nativeReport.first_edit.candidate.trace));
    if(trial)this._drawNativeTrial(trial,sketch);
    else if(selectedNative)for(const line of this._nativeReport.first_edit.candidate.lines){
      sketch.append(this._mapLine(line,'#202020',6,false),this._mapLine(line,'#ffcc40',3,true));
    }
    for(const [i,r] of this.regions.entries()){
      if(pending&&!transfer&&(r.id===pending.first||r.id===pending.other))continue;
      const polygons=changed.get(r.id)||r.polygons;
      const selected=r.id===this.selected,el=this._path(polygons,COLORS[i%COLORS.length],pending&&!transfer?'.20':selected?'.56':'.35',selected);
      el.dataset.region=r.id;rooms.append(el);
      const area=this._knownArea(r.area_id);
      this._label(polygons,area?`${i+1} · ${area.name}`:String(i+1),rooms,.04);
    }
    const witness=this._witnessPreview;
    if(witness?.zone===this.selected&&this._canReviewWitness()&&!this.mode){
      const piece=this._path(witness.review.piece,'#ffdf4d','.55',false);
      piece.setAttribute('stroke-width','3');sketch.append(piece);
      for(const line of witness.review.lines)sketch.append(this._mapLine(line,'#19242c',6,false),this._mapLine(line,'#38bdf8',3,true));
    }
    if(transfer){
      const piece=this._path(pending.piece,'#ffdf4d','.50',false);
      piece.setAttribute('stroke-width','3');sketch.append(piece);
    }else if(choice){
      const first=this.regions.findIndex(r=>r.id===pending.first);
      for(const [i,r] of choice.changes.entries()){
        rooms.append(this._path(r.polygons,COLORS[(first+i)%COLORS.length],'.64',i===0));
        this._label(r.polygons,choice.changes.length===2?(i?'B':'A'):'Merged',rooms,.04);
      }
      for(const item of pending.choices){
        if(item===choice)continue;
        const color=item.id==='robot'?'#ff79da':'#fff';
        for(const line of item.lines)sketch.append(this._mapLine(line,color,2,true));
      }
      for(const line of choice.lines){
        const color=choice.id==='robot'?'#ff79da':'#fff';
        sketch.append(this._mapLine(line,'#202020',6,false),this._mapLine(line,color,3,false));
      }
    }
    if(this.mode==='divide'&&this.points.length){
      const guide=this._mapLine([],'white',2,true);guide.setAttribute('data-draw-guide','');sketch.append(guide);
    }
    for(const p of this.points){
      const dot=svg('circle');dot.setAttribute('cx',p.x);dot.setAttribute('cy',p.y);
      dot.setAttribute('r',Math.min(...this._size)*.009);dot.setAttribute('fill','#fff');dot.setAttribute('stroke','#173741');sketch.append(dot);
    }
  }
  _point(e){
    const m=this.q('map').getScreenCTM();if(!m)return null;
    const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(m.inverse());
    return p.x>=0&&p.y>=0&&p.x<=this._size[0]&&p.y<=this._size[1]?{x:p.x,y:p.y}:null;
  }
  _path(polygons,color,opacity,selected){
    const el=svg('path');el.setAttribute('d',pathOf(polygons));el.setAttribute('fill-rule','evenodd');
    el.setAttribute('fill',color);el.setAttribute('fill-opacity',opacity);el.setAttribute('stroke',selected?'#fff':color);
    el.setAttribute('stroke-width',selected?'3':'2');el.setAttribute('vector-effect','non-scaling-stroke');return el;
  }
  _label(polygons,label,layer,ratio){
    const ring=polygons[0]?.[0];if(!ring?.length)return;
    const center=ring.length<1600?roomLabelPoint(ring):ring[0];
    layer.append(this._mapLabel(center,label,Math.min(...this._size),ratio));
  }
  _mapLabel(center,label,span,ratio){
    const text=svg('text');
    for(const [k,v] of Object.entries({x:center.x,y:center.y,'font-size':span*ratio,fill:'white',stroke:'#202020',
      'stroke-width':span*.005,'paint-order':'stroke','text-anchor':'middle','pointer-events':'none'}))text.setAttribute(k,v);
    text.textContent=label;return text;
  }
  _mapLine(points,color,width,dashed){
    const line=svg('polyline');
    for(const [k,v] of Object.entries({points:points.map(tuple).join(' '),fill:'none',stroke:color,
      'stroke-width':width,'stroke-linecap':'round','stroke-linejoin':'round','vector-effect':'non-scaling-stroke',
      'pointer-events':'none'}))line.setAttribute(k,v);
    if(dashed)line.setAttribute('stroke-dasharray','6 4');
    return line;
  }

  async _showAssignments(){
    if(!this._robotReady()||!this.regions.length||this.mode||this.pending||this.review)return;
    await this._perform(async()=>{
      const catalog=await this._robotRequest('areas');
      return ()=>{
        this._catalog=catalog;this.assigning=true;
        this._setStatus('Select a Home Assistant Area for each room. Save the draft before reviewing for publish.');
      };
    });
  }
  _usedPlans(){
    const used=new Set(this.regions.map(r=>r.area_id));
    return this.newRooms.filter(plan=>used.has(plan.id));
  }
  _knownArea(id){return this._catalog?.areas.find(a=>a.id===id)||this.newRooms.find(a=>a.id===id);}
  _assignArea(id,areaId,plan){
    if(!this._robotReady()||!this.assigning||this.review||!this.regions.some(r=>r.id===id))return;
    this._rememberRobot();
    if(plan)this.newRooms=[...this.newRooms,plan];
    this.regions=this.regions.map(r=>r.id===id?{...r,area_id:areaId}:r);
    this.newRooms=this._usedPlans();this.selected=id;this.dirty=true;
    this._setStatus(plan?'New Area planned. It will be created only when you publish.':'Area assignment updated in the draft.');
    this._render();this.q(`assign-${id}`)?.focus();
  }
  _showNewArea(id){
    if(!this._robotReady()||!this.assigning||this.review)return;
    this.areaIntent=id;this.q('name').value='';this.q('name').setCustomValidity('');
    this.q('floor').replaceChildren(option('','No floor'),...this._catalog.floors.map(f=>option(f.id,f.name)));
    this.q('newroom').showModal();this.q('name').focus();
  }
  _addNewArea(){
    const name=this.q('name').value.trim(), id=this.areaIntent;
    if(!name||!id||!this.assigning||!this._robotReady()||this.review)return;
    const input=this.q('name');
    if([...this._catalog.areas,...this.newRooms].some(a=>a.name.toLocaleLowerCase()===name.toLocaleLowerCase())){
      input.setCustomValidity('That name already exists. Select the existing Area instead.');input.reportValidity();return;
    }
    const plan={id:uid('area'),name,floor_id:this.q('floor').value||null};
    this.q('newroom').close();this._assignArea(id,plan.id,plan);
  }
  _publishable(){
    return Boolean(this._robotReady()&&this.assigning&&this._catalog&&!this.dirty&&!this._data.published&&
      this._data.revision&&this.regions.length&&this.regions.every(r=>this._knownArea(r.area_id)));
  }
  async _publishRobot(){
    if(!this.review||!this._publishable())return;
    await this._perform(async()=>{
      const result=await this._robotRequest('publish',{published_revision:this._data.published_revision});
      return ()=>{
        this._data={...this._data,published:true,published_revision:result.published_revision,native_divide_test:result.native_divide_test};
        this._catalog={areas:result.areas,floors:result.floors};
        this.regions=result.regions;this.newRooms=[];this.review=false;this._nativeReport=null;this._lanSession=null;this._lanRpc=null;this._divideTest=null;
        this._setStatus(`Layout ${result.published_revision} published in Home Assistant. The robot map is unchanged.${
          result.native_sync==='unconfirmed'?' A previous native write remains unconfirmed; check the map before using Space Cleaning.':''}`,
          result.native_sync==='unconfirmed');
      };
    });
  }
  _renderAssignments(){
    const assigning=Boolean(this.assigning&&this._catalog),ready=this._robotReady();
    this.q('stages').hidden=!this.regions.length;
    this.q('assign-areas').hidden=assigning;
    this.q('assign-areas').disabled=!ready||Boolean(this.mode||this.pending);
    this.q('edit-divisions').hidden=!assigning;this.q('edit-divisions').disabled=!ready||this.review;
    const section=this.q('assignments');section.hidden=!assigning;
    if(!assigning)return;
    const list=this.q('assign-list');list.replaceChildren();
    const areas=[...this._catalog.areas].sort((a,b)=>a.name.localeCompare(b.name));
    const captions=new Map(this._catalog.floors.map(f=>[f.id,f.name]));
    for(const [i,r] of this.regions.entries()){
      const row=document.createElement('div'),label=document.createElement('label'),select=document.createElement('select');
      row.className='row';row.dataset.selected=String(r.id===this.selected);
      label.htmlFor=select.id=`assign-${r.id}`;
      label.textContent=this._zoneTitle(r,i);
      const current=this._knownArea(r.area_id);
      select.append(option('',r.area_id&&!current?'Missing Area — reassign':'Unassigned'));
      for(const a of areas)select.append(option(a.id,`${a.name}${captions.has(a.floor_id)?` · ${captions.get(a.floor_id)}`:''}`));
      for(const a of this.newRooms)select.append(option(a.id,`${a.name} (new on publish)`));
      select.append(option(':new','Create New Area…'));
      select.value=current?.id||'';select.disabled=!ready||this.review;
      select.onfocus=()=>{
        if(this.selected===r.id)return;
        this.selected=r.id;
        for(const [index,item] of this.regions.entries()){
          list.children[index].dataset.selected=String(item.id===r.id);
          this.q('robot-zones').children[index].setAttribute('aria-pressed',String(item.id===r.id));
        }
        this._drawRobot();
      };
      select.onchange=()=>{
        if(select.value===':new'){select.value=current?.id||'';this._showNewArea(r.id);}
        else this._assignArea(r.id,select.value||null);
      };
      row.append(label,select);list.append(row);
    }
    const missing=this.regions.filter(r=>!this._knownArea(r.area_id)).length;
    this.q('assign-summary').textContent=!ready&&!this._busy?'Coverage is not verified. Refresh or reload the cached map.':
      missing?`${missing} room(s) still need a Home Assistant Area.`:
      this.dirty?'All rooms assigned. Save the draft to review it for publish.':
      this._data?.published?'This saved draft is already the published layout.':'All rooms assigned. Review the saved draft before publishing.';
    this.q('review-layout').hidden=Boolean(this.review||this._data?.published&&!this.dirty);
    this.q('review-layout').disabled=!this._publishable();
    this.q('review').hidden=!this.review;
    this.q('publish-layout').disabled=!this.review||!this._publishable();
    this.q('cancel-review').disabled=this._busy;
    this.q('publish-summary').textContent=`${this.regions.length} room(s) cover all verified traversable floor exactly once. `+
      `${this._usedPlans().length} new Area(s) will be created. This replaces the layout used by Spaces and Assist, not the robot’s map.`;
  }

  _chosen(){return this.regions.find(r=>r.id===this.selected);}
  _editable(){return Boolean(this._hass?.user?.is_admin&&this._source&&this._size&&!this._loading&&!this._busy&&!this._needsRefresh);}
  async _perform(task){
    if(!this._robotReady())return;
    const gen=this._generation;this._busy=true;this._render();
    try{const commit=await task();if(gen===this._generation)commit();}
    catch(err){if(gen===this._generation)this._setStatus(err.message||'The room edit could not be verified.',true);}
    finally{if(gen===this._generation){this._busy=false;this._render();}}
  }
  _nativeStatus(id,text,error=false){
    const status=this.q(id);status.textContent=text;status.dataset.error=String(error);
  }
  _renderNativeDiagnostics(){
    const allowed=this._hass?.user?.is_admin===true;
    this.q('native-diagnostics').hidden=!allowed;
    this.q('native-diag-read').disabled=!allowed||Boolean(this._nativeDiagRun||this._recoveryApplyRun);
    this._updateRepairSaveControls();
  }
  async _readNativeDiagnostics(){
    if(!this._hass?.user?.is_admin||this._nativeDiagRun||this._recoveryApplyRun)return;
    const run=this._nativeDiagRun={};
    this.q('native-diag-report').hidden=true;this._clearRecovery();
    const status=(text,error=false)=>this._nativeStatus('native-diag-status',text,error);
    status('Reading the active Roborock map and room table. No changes will be sent.');
    this._renderNativeDiagnostics();
    try{
      const report=await withNativeReadDeadline(()=>this._hass.callWS({
        type:'vacuum_manager/room_layout/native_map_diagnostics',build_id:ROOM_BUILD}));
      if(this._nativeDiagRun!==run)return;
      if(report?.build_id!==ROOM_BUILD)throw new Error('Room editor and backend builds do not match. Reload Home Assistant.');
      this._showNativeDiagnostics(report);
      status(report.freshness==='refreshed'?'Read complete. Core refreshed the active map and room table.':
        `Cached result only. ${report.warning||'A fresh read was not confirmed.'}`);
      await this._showRecovery(report,run);
    }catch(err){
      if(this._nativeDiagRun===run)status(err?.message||'Native map diagnostics could not return a report.',true);
    }finally{
      if(this._nativeDiagRun===run){this._nativeDiagRun=null;this._renderNativeDiagnostics();}
    }
  }
  _showNativeDiagnostics(report){
    const [left,top,width,height,scale]=report.frame;
    this.q('native-diag-map').textContent=`Active map flag ${report.active_flag}; V1 index ${report.map_index??'not reported'}; `+
      `frame sequence ${report.map_sequence??'not reported'}. Grid origin (${left}, ${top}), grid ${width} × ${height}, `+
      `render scale ${scale}×, image ${report.size.join(' × ')} px. Scan: ${report.scan_cells}; unknown: ${report.unknown_cells} cells.`;
    const compare=report.comparison;
    const result={match:'matches',differs:'differs',not_recorded:'not recorded'};
    const outcome=key=>result[compare[key]]||'unavailable';
    const row=(list,text)=>{const li=document.createElement('li');li.textContent=text;list.append(li);return li;};
    const comparisons=this.q('native-diag-comparison');comparisons.replaceChildren();
    row(comparisons,compare.draft_revision==null?'No saved draft.':`Saved draft ${compare.draft_revision}: `+
      `map frame/binding ${outcome('draft_frame')}; footprint ${outcome('draft_footprint')}.`);
    row(comparisons,compare.published_revision==null?'No published layout.':`Published layout ${compare.published_revision}: `+
      `map frame/binding ${outcome('published_frame')}; footprint ${outcome('published_footprint')}; `+
      `Space binding/calibration ${outcome('published_binding_calibration')}; saved image `+
      `${compare.published_size?.join(' × ')||'not recorded'} px.`);
    row(comparisons,'Older saves store fingerprints, not individual historical grid fields. A difference does not identify which input changed.');
    const receipt=report.divide_receipt;
    this.q('native-diag-receipt').textContent=receipt?`Stored Divide receipt: segment ${receipt.segment??'not recorded'}, `+
      `${receipt.send_attempts??'unknown'} send attempt(s), ${receipt.retry_ack_seen?'retry acknowledgment seen, ':''}`+
      `terminal result ${receipt.status||'not recorded'}, read-back ${receipt.readback||'not recorded'}. `+
      (receipt.unconfirmed?'Still unconfirmed. ':'')+'Diagnostics do not clear the receipt.':'No stored Divide receipt.';
    this.q('native-diag-divide-evidence').textContent=(receipt?(
      (receipt.published_revision!=null?`Original published revision: ${receipt.published_revision}. `:'')+
      (receipt.baseline_recorded?'Pre-Divide geometry is recorded locally. ':'No saved pre-Divide geometry is available; this read cannot verify the old split. ')):'')+
      (report.overlap_status==='compared'?(report.freshness==='refreshed'?'Refreshed':'Cached')+
        ` native geometry can be compared against published layout ${compare.published_revision}. `+
        'This shows where the rooms are now, not what caused the split.':'');
    const overlap={compared:'Overlap shows current native floor against published Home Assistant Area outlines. It does not verify or change either layout.',
      frame_not_verified:'Not comparing published Areas: the saved frame or calibration is not verified against this map.',
      no_published_layout:'No published Area outlines to compare.',no_known_areas:'No current Home Assistant Areas for the published outlines.',
      unavailable:'Published Area outlines could not be compared.'};
    this.q('native-diag-overlap').textContent=(overlap[report.overlap_status]||'')+' Native names are not cleaning presets.';
    const summary=rows=>rows.map(({area_name,px2})=>`${area_name}: ${px2} px²`).join(', ');
    const segments=this.q('native-diag-segments');segments.replaceChildren();
    if(!report.segments.length)row(segments,'No native segment IDs reported for this map.');
    for(const segment of report.segments){
      const evidence=[segment.map_room?'map room':'no map room',segment.table_entry?'room table':'no room-table entry'];
      if(segment.component_count!=null)evidence.push(`${segment.component_count} floor piece(s), ${segment.area_px2} px²`);
      else evidence.push('no verified traversable shape');
      if(segment.published_overlaps.length)evidence.push(`published overlap: ${summary(segment.published_overlaps)}`);
      const item=row(segments,`Segment ${segment.id} — ${segment.name||'no name reported'} (${evidence.join('; ')}).`);
      if(segment.small_pieces.length){
        const pieces=document.createElement('ul');item.append(pieces);
        for(const part of segment.small_pieces){
          const [x0,y0,x1,y1]=part.bounds;
          row(pieces,`${part.area_px2} px² at image bounds (${x0}, ${y0})–(${x1}, ${y1})`+
            (part.published_overlaps.length?`; published overlap: ${summary(part.published_overlaps)}`:'')+'.');
        }
        if(segment.component_count>segment.small_pieces.length)row(pieces,'Showing the smallest eight floor pieces.');
      }
    }
    this.q('native-diag-report').hidden=false;
  }
  _clearRecovery(){
    if(this._recoveryUrl)URL.revokeObjectURL(this._recoveryUrl);
    this._recoveryUrl=null;this._recovery=null;this._resetCoverageRepair();this._repairSaveExpired=false;
    this.q('recovery-save-status').textContent='';
    this.q('recovery-sequence').open=false;
    this.q('recovery-preview').hidden=true;
    this.q('recovery-references').replaceChildren();
    this.q('recovery-layers').replaceChildren();
    this.q('recovery-areas').replaceChildren();
    this.q('recovery-map').querySelector('image').removeAttribute('href');
    this.q('recovery-status').textContent='';
  }
  async _showRecovery(report,run){
    const recovery=report.recovery;
    if(!recovery)return;
    const state={ready:'frame verified',not_saved:'no saved reference',frame_not_verified:'map frame or binding not verified; no overlay',
      no_outlines:'no saved outlines',too_complex:'outlines exceed preview limits',unavailable:'could not read the saved outlines'};
    const statuses=this.q('recovery-references'),refs=[];
    for(const [key,label] of [['published','Published layout'],['draft','Saved draft']]){
      const ref=recovery.references[key],item=document.createElement('li');
      const title=`${label}${ref.revision==null?'':` ${ref.revision}`}`;
      const footprint={match:'matches',differs:'differs',not_recorded:'not recorded'}[ref.footprint];
      item.textContent=`${title}: ${state[ref.state]||'unavailable'}${footprint?`; footprint ${footprint}`:''}.`;
      statuses.append(item);
      if(ref.state==='ready')refs.push(option(key,title));
    }
    if(!refs.length)return;
    const status=this.q('recovery-status');
    status.textContent='Loading the matching diagnostic map image…';
    let url;
    try{
      const bytes=Uint8Array.from(atob(recovery.image),c=>c.charCodeAt(0));
      url=URL.createObjectURL(new Blob([bytes],{type:'image/png'}));
      const probe=new Image();probe.src=url;await probe.decode();
      if(this._nativeDiagRun!==run||!this._hass?.user?.is_admin)return;
      const size=[probe.naturalWidth,probe.naturalHeight];
      if(!matchesSize(report.size,size)||!size.every(n=>n>0&&n<=20000))throw new Error('The preview image does not match the diagnostic map dimensions.');
      const map=this.q('recovery-map'),image=map.querySelector('image');
      map.setAttribute('viewBox',`0 0 ${size.join(' ')}`);
      image.setAttribute('width',size[0]);image.setAttribute('height',size[1]);image.setAttribute('href',url);
      this._recovery={...recovery,size};
      const select=this.q('recovery-reference');select.replaceChildren(...refs);select.value=refs[0].value;
      this._renderRecovery(true);
      this._recoveryUrl=url;url=null;
      status.textContent='';this.q('recovery-preview').hidden=false;
    }catch(err){
      if(this._nativeDiagRun===run){this._recovery=null;status.textContent=err?.message||'The recovery map image could not be displayed.';}
    }finally{if(url)URL.revokeObjectURL(url);}
  }
  _resetCoverageRepair(){this._coverageRepair={active:false,gap:null,choices:new Map()};}
  _repairPlan(){
    if(!this._hass?.user?.is_admin||this.q('recovery-reference').value!=='published')return null;
    return this._recovery?.references.published.repair;
  }
  _repairRoomOptions(part){
    const rooms=this._recovery.references.published.rooms;
    return (part.rooms.length?part.rooms:rooms.map((_,i)=>i)).filter(i=>rooms[i].assignment==='area');
  }
  _previewRepairOwner(part,i){return part.rooms.length===1?part.rooms[0]:this._coverageRepair.choices.get(i);}
  _repairSaveBlock(plan){
    if(this._recoveryApplyRun)return 'Rechecking the current floor and saved revisions…';
    if(this._repairSaveExpired)return 'Read diagnostics again before attempting another repair save.';
    if(!plan.save?.stamp)return plan.save?.blocked==='overlap'?'Existing overlaps must be resolved before a repair draft can be saved.':
      plan.save?.blocked==='area'?'Every published room must have an existing Home Assistant Area.':'Saving is not available for this preview.';
    if(this.dirty||this.mode||this.pending||this.review)return 'Finish or discard your current editor changes before saving a repair.';
    if(this._nativeDiagRun||this._busy||this._loading)return 'Wait for the current operation to finish.';
    const owners=plan.gaps.map((part,i)=>this._previewRepairOwner(part,i));
    if(owners.includes(undefined))return 'Assign every remaining yellow gap before saving the repair.';
    if(plan.rooms.some((room,i)=>!room.polygons.length&&!owners.includes(i)))return 'A saved room has no floor in this proposal. Its assignment cannot be removed by this repair.';
    return '';
  }
  _updateRepairSaveControls(){
    const plan=this._repairPlan();
    const active=plan?.state==='ready'&&this._coverageRepair?.active;
    for(const id of ['recovery-reference','recovery-repair-toggle','recovery-gap','recovery-gap-room']){
      this.q(id).disabled=Boolean(this._recoveryApplyRun);
    }
    this.q('recovery-draft-save').hidden=!active;
    const block=active?this._repairSaveBlock(plan):'';
    this.q('recovery-save-repair').disabled=!active||Boolean(block);
    this.q('recovery-save-note').textContent=block||(active?(plan.save.draft_revision?
      `Replaces saved draft ${plan.save.draft_revision} with the reviewed repair. Publication is separate.`:
      'Saves a new Home Assistant draft only. Publication is separate.'):'');
  }
  async _saveCoverageRepair(){
    const plan=this._repairPlan();
    if(plan?.state!=='ready'||!this._coverageRepair?.active||this._repairSaveBlock(plan))return;
    const {stamp,draft_revision}=plan.save;
    const published_revision=this._recovery.references.published.revision;
    const question=(draft_revision?`Replace saved draft ${draft_revision} with this repair from published layout ${published_revision}?`:
      `Save this repair from published layout ${published_revision} as a new draft?`)+
      ' The published layout and Roborock map will not change.';
    if(!window.confirm(question))return;
    const choices=[...this._coverageRepair.choices.entries()];
    const run=this._recoveryApplyRun={};
    this._busy=true;
    this.q('recovery-save-status').textContent='Reading the current floor before saving the Home Assistant draft…';
    this._render();
    let saved;
    try{
      const result=await this._hass.callWS({type:'vacuum_manager/room_layout/save_repair_draft',build_id:ROOM_BUILD,
        stamp,draft_revision,published_revision,choices});
      if(this._recoveryApplyRun!==run)return;
      if(result?.draft_revision!==draft_revision+1||result.published_revision!==published_revision){
        throw new Error('The save reply could not be verified. Check the saved draft before retrying.');
      }
      saved=result.draft_revision;
      this.q('recovery-save-status').textContent=`Saved repair as draft ${saved}. Published layout ${published_revision} and the Roborock map are unchanged.`;
    }catch(err){
      if(this._recoveryApplyRun===run)this.q('recovery-save-status').textContent=err?.message||'Could not confirm the repair save. Check the saved draft before retrying.';
    }finally{
      if(this._recoveryApplyRun===run){
        this._repairSaveExpired=true;
        this._busy=false;this._recoveryApplyRun=null;this._render();
      }
    }
    if(saved)await this._loadRobot();
  }
  _renderCoverageRepair(ref,plan,layers,labels,span,roomName){
    const {choices}=this._coverageRepair;
    const roomFor=(part,i)=>this._previewRepairOwner(part,i);
    const remaining=plan.gaps.filter((part,i)=>roomFor(part,i)===undefined);
    const amount=value=>`${value>0&&value<.0005?'<0.001':Number(value.toFixed(3))} px\u00b2`;
    const review=plan.gaps.map((part,i)=>({part,i}));
    const selected=review.find(({i})=>i===this._coverageRepair.gap)??
      review.find(({part})=>part.rooms.length>1)??review.find(({part})=>!part.rooms.length)??review[0];
    this._coverageRepair.gap=selected?.i??null;
    const reviewControls=this.q('recovery-repair-review'),gapSelect=this.q('recovery-gap');
    const roomSelect=this.q('recovery-gap-room'), detail=this.q('recovery-gap-detail');
    reviewControls.hidden=detail.hidden=!selected;
    if(selected){
      gapSelect.replaceChildren(...review.map(({part,i})=>option(String(i),`Gap ${i+1} (${amount(part.px2)})`+
        (part.rooms.length===1?` — proposed for room ${part.rooms[0]+1}`:
          choices.has(i)?' — preview choice set':part.rooms.length?' — choose room':' — no adjacent room; choose manually'))));
      gapSelect.value=String(selected.i);
      const {part,i}=selected;
      const options=part.rooms.length===1?[]:this._repairRoomOptions(part);
      this.q('recovery-gap-room-label').hidden=roomSelect.hidden=!options.length;
      roomSelect.replaceChildren(option('','Leave unresolved'),...options.map(j=>option(String(j),`${j+1}. ${roomName(ref.rooms[j])}`)));
      roomSelect.value=choices.has(i)?String(choices.get(i)):'';
      detail.textContent=part.rooms.length===1?`Gap ${i+1} is proposed for ${part.rooms[0]+1}. ${roomName(ref.rooms[part.rooms[0]])}, the only room sharing an edge.`:
        part.rooms.length?`Gap ${i+1} shares an edge with more than one room. Your choice is for this preview only.`:
        `Gap ${i+1} has no adjacent room. Select its existing room only if you recognize where it belongs. No room is inferred.`;
    }
    const patched=plan.gaps.length-remaining.length;
    this.q('recovery-coverage').textContent=`Proposed floor: ${amount(remaining.reduce((sum,p)=>sum+p.px2,0))} uncovered (yellow); `+
      `${ref.overlaps.px2===0&&ref.overlaps.polygons.length?'<0.001':ref.overlaps.px2} px\u00b2 covered by multiple outlines (red); `+
      `0 px\u00b2 outside known floor after trimming. ${patched} gap patch(es) filled; ${remaining.length} unresolved.`;
    const owners=plan.gaps.map((part,i)=>roomFor(part,i));
    const empty=plan.rooms.filter((room,i)=>!room.polygons.length&&!owners.includes(i)).length;
    this.q('recovery-repair-note').textContent='Green marks proposed fills; yellow gaps and red overlaps still need review. '+
      'Preview choices are not saved until you explicitly save the repair draft. Saved Area assignments are preserved.'+
      (empty?` ${empty} saved room(s) have no floor left after trimming; their assignments are still listed.`:'');
    plan.gaps.forEach((part,i)=>{
      const room=roomFor(part,i),match=room!==undefined;
      layers.append(this._path(part.polygons,match?'#1ac68e':'#ffdc3d','.73',false));
      if(selected?.i===i){
        const outline=this._path(part.polygons,'#fff','0',true);
        outline.setAttribute('stroke-dasharray','5 3');layers.append(outline);
        labels.push(this._mapLabel(part.label,match?`Gap ${i+1} → ${room+1}`:`Gap ${i+1}`,span,.028));
      }
    });
  }
  _renderRecovery(resetNative=false){
    if(!this._recovery||!this._hass?.user?.is_admin)return;
    const selected=this.q('recovery-reference').value;
    const {references,size,native_intersections:native,unresolved_cells:unresolved}=this._recovery;
    const ref=references[selected];if(ref?.state!=='ready')return;
    const repair=this._repairPlan(),toggle=this.q('recovery-repair-toggle');
    const proposed=repair?.state==='ready'&&this._coverageRepair.active;
    toggle.hidden=repair?.state!=='ready';toggle.setAttribute('aria-pressed',String(proposed));
    this.q('recovery-map').setAttribute('aria-label',proposed?
      'Proposed repair outlines, fills and remaining floor coverage issues':
      'Saved room outlines, selected native segment and floor coverage on the diagnostic map snapshot');
    this.q('recovery-repair-review').hidden=this.q('recovery-gap-detail').hidden=true;
    this.q('recovery-repair-note').textContent=({needs_fresh_map:'Coverage repair needs a fresh diagnostic map read.',
      unclassified_floor:'Coverage repair is unavailable while the map has unclassified cells.',
      no_changes:'No coverage changes to preview against this map.',too_complex:'Coverage repair exceeds preview limits.',
      unavailable:'Could not calculate a coverage repair from this snapshot.'})[repair?.state]||'';
    const nativeSelect=this.q('recovery-native'), nativeLabel=this.q('recovery-native-label');
    nativeSelect.hidden=nativeLabel.hidden=proposed||selected!=='published'||native.state!=='ready';
    const px=record=>`${record.px2===0&&record.polygons.length?'<0.001':record.px2} px²`;
    if(resetNative){
      nativeSelect.replaceChildren(option('','None'),...(nativeSelect.hidden?[]:native.choices.map((part,i)=>
        option(String(i),`Segment ${part.segment} \u00d7 ${part.area_name} (${px(part)})`+
          (part.larger_overlap_area?` \u2014 mostly overlaps ${part.larger_overlap_area}`:'')))));
      nativeSelect.value='';
    }
    const choice=(!nativeSelect.hidden&&nativeSelect.value!=='')?native.choices[Number(nativeSelect.value)]:null;
    const outline=choice?native.outlines?.[String(choice.segment)]:null;
    this.q('recovery-native-detail').textContent=choice?`Purple: segment ${choice.segment} \u2229 published ${choice.area_name} (${px(choice)}). `+
      (outline?.length?'Cyan: current native segment outline. ':'')+
      (choice.larger_overlap_area?`The segment mostly overlaps ${choice.larger_overlap_area} but extends into ${choice.area_name}. `:'')+
      'This is an intersection, not verified native ownership.':
      !proposed&&selected==='published'&&native.state==='too_complex'?'Native overlap overlays exceed preview limits; see the segment table.':
      nativeSelect.hidden?'':'Select a native overlap to see where a segment intersects a published Area.';
    this.q('recovery-coverage').textContent=`Current floor: ${px(ref.gaps)} uncovered (yellow); ${px(ref.overlaps)} covered by multiple saved outlines (red). `+
      `Saved outlines outside known floor: ${px(ref.outside)} (gray dashes). `+
      (unresolved?`${unresolved} unclassified cell(s); coverage totals apply only to known traversable floor.`:
        'Coverage counts outlines, not Area assignments or native segment ownership.');
    const layers=this.q('recovery-layers'),areas=this.q('recovery-areas'),labels=[];
    layers.replaceChildren();areas.replaceChildren();
    const roomName=room=>({area:room.name,pending:`${room.name} (pending new Area)`,
      missing:`${room.name} (Area no longer found)`,unassigned:'Unassigned'})[room.assignment];
    const span=Math.min(...size);
    const overlay=this._renderNativeSequence(ref,roomName,proposed,resetNative);
    for(const [i,room] of ref.rooms.entries()){
      const color=COLORS[i%COLORS.length],item=document.createElement('li');
      const displayed=proposed?repair.rooms[i]:room;
      const gainsFloor=proposed&&!displayed.polygons.length&&repair.gaps.some((part,j)=>this._previewRepairOwner(part,j)===i);
      const projected=overlay?.projected?.get(i+1);
      if(overlay?.projected&&!projected)continue;
      item.textContent=roomName(room)+(projected?` \u2014 projected ${projected.ref}`:'')+(proposed&&!displayed.polygons.length&&!gainsFloor?' — no floor in proposal':'');
      areas.append(item);
      if(displayed.polygons.length)layers.append(this._path(displayed.polygons,color,projected?'.46':'.18',false));
      if(displayed.label)labels.push(this._mapLabel(displayed.label,String(overlay?.projected?overlay.number.get(i+1):i+1),span,.034));
    }
    if(proposed)this._renderCoverageRepair(ref,repair,layers,labels,span,roomName);
    for(const [part,color,opacity,dashed] of [[proposed?null:ref.outside,'#64748b','.20',true],
      [proposed?null:ref.gaps,'#ffdc3d','.73'],[ref.overlaps,'#f53131','.76'],[choice,'#bd55f5','.79']]){
      if(!part?.polygons.length)continue;
      const path=this._path(part.polygons,color,opacity,false);
      if(dashed)path.setAttribute('stroke-dasharray','7 4');
      layers.append(path);
    }
    if(outline?.length)layers.append(this._path(outline,'#00d5ee','0',false));
    if(overlay?.blocker?.polygons.length)layers.append(this._path(overlay.blocker.polygons,'#ff8a33','.62',true));
    if(overlay?.step)for(const line of overlay.step.lines){
      layers.append(this._mapLine(line,'#202020',6,false),
        this._mapLine(line,overlay.step.kind==='divide'?'#58e9ff':'#ffd464',3,false));
    }
    if(overlay?.rejection){
      const trial=overlay.rejection;
      const conditional=trial.conditional_detached?.pieces||[];
      const detached=[...conditional,...(trial.detached?[trial.detached]:[])];
      if(trial.component_polygons?.length){
        const component=this._path(trial.component_polygons,'#ff8a33','.28',false);
        component.setAttribute('stroke-dasharray','7 4');layers.append(component);
      }
      for(const patch of trial.ownership?.patches||[]){
        if(patch.polygons.length)layers.append(this._path(patch.polygons,trial.ownership.status==='split_rooms'&&patch.side===2?
          '#a78bfa':'#e879f9','.67',false));
      }
      for(const part of detached){
        if(!part.polygons?.length)continue;
        const piece=this._path(part.polygons,'#fbbf24','.43',false);
        piece.setAttribute('stroke-dasharray','7 4');layers.append(piece);
      }
      for(const part of conditional){
        const ring=part.polygons[0]?.[0];
        if(ring?.length){
          const center=ring.length<1600?roomLabelPoint(ring):ring[0];
          labels.push(this._mapLabel(center,`C${part.number}`,span,.028));
        }
      }
      if(trial.stroke)layers.append(this._mapLine(trial.stroke,'#202020',6,false),this._mapLine(trial.stroke,'#fff',3,true));
      if(trial.rounded)layers.append(this._mapLine(trial.rounded,'#67e8f9',2,false));
      if(overlay.roundingLine)layers.append(this._mapLine(overlay.roundingLine,'#4ade80',2,true));
      for(const line of trial.crossings||[])layers.append(this._mapLine(line,'#fb535c',4,false));
      const grid=trial.detached?.cell_marks;
      for(const mark of grid?.marks||[]){
        const color=mark.kind==='ambiguous'?'#f97316':'#a3e635';
        const cell=svg('rect');
        for(const [key,value] of Object.entries({x:mark.x,y:mark.y,width:grid.cell_size,height:grid.cell_size,
          fill:color,'fill-opacity':.6,stroke:color,'stroke-width':1.5,'vector-effect':'non-scaling-stroke'}))cell.setAttribute(key,value);
        layers.append(cell);
      }
    }
    layers.append(...labels);
    this._updateRepairSaveControls();
  }
  _renderNativeSequence(ref,roomName,repairActive,reset){
    const plan=ref.sequence,box=this.q('recovery-sequence');
    const select=this.q('recovery-sequence-overlay'),note=this.q('recovery-sequence-note');
    box.hidden=!plan||repairActive;
    if(box.hidden||reset)select.value='';
    if(box.hidden)return null;
    const states={needs_fresh_map:'Read a fresh native map before planning.',
      unclassified_floor:'Unclassified floor prevents a sequence preview.',
      map_index_unverified:'No verified V1 map index.',
      target_coverage:'The saved target has gaps, overlaps or outside-floor geometry against this read.',
      native_geometry_unverified:'Native segmentation could not be verified against the known floor.',
      too_complex:'Geometry exceeds preview limits.',unavailable:'Could not build a sequence for this snapshot.',
      matches:'The current native geometry already matches these rooms.',
      planned:'The model can account for every target room.',
      partial:'Partial preview: some rooms cannot be resolved by this planner.',
      blocked:'No sequence found for this target with the supported operations.'};
    const steps=plan.steps||[],blockers=plan.blockers||[],final=plan.final||[];
    const divides=steps.filter(step=>step.kind==='divide').length;
    const conditional=steps.some(step=>step.grid_only||step.detached_pieces||step.cut_piece_counts?.some(n=>n>1));
    this.q('recovery-sequence-summary').textContent=(states[plan.state]||'Sequence preview unavailable.')+
      (plan.target_count?` ${divides} divide(s), ${steps.length-divides} merge(s); ${final.length} of ${plan.target_count} target rooms resolved in the model.`:'')+
      (plan.divide_order==='smallest_valid_first'&&divides?' Divides prefer the smaller output by native floor-cell count, with a one-step continuation check for alternatives.':'')+
      (conditional?' Conditional projection: see the geometry assumptions beside the proposed divides.':'')+
      (plan.limited?' The bounded search reached a limit.':'')+' No robot operation was verified or sent.';
    const room=n=>`${n}. ${roomName(ref.rooms[n-1])}`;
    const list=(id,texts)=>this.q(id).replaceChildren(...texts.map(text=>{
      const item=document.createElement('li');item.textContent=text;return item;
    }));
    const kind=step=>step.kind==='divide'?'Divide':'Merge';
    list('recovery-sequence-steps',steps.map(step=>`${kind(step)} ${step.inputs.join(' + ')} \u2192 `+
      step.outputs.map((out,i)=>`${out} (${step.outputs_rooms[i].map(room).join(' + ')})`).join(' / ')+
      (step.primary?`; largest starting fragment ${step.primary}`:'')+
      (step.endpoints_mm?`; endpoints ${step.endpoints_mm.map(p=>`(${p.join(', ')})`).join(' to ')} mm`:'')+
      (Number.isInteger(step.affected_floor_cells)?`; ${step.affected_floor_cells} native floor cells on the smaller output`:'')+
      (step.lookahead_reordered?'; preferred over a smaller cut that blocked a follow-on divide':'')+
      (step.focus_room?`; isolates ${room(step.focus_room)} first and keeps linked floor in the other output`:'')+
      (step.checked_components>1?`; one stroke across ${step.checked_components} components`:'')+
      (step.grid_only?'; cell-centre match only, not an exact outline':'')+
      (step.grid_detached?.length?'; '+step.grid_detached.map(part=>
        `detached component ${part.component}: all ${part.cells} native cell centres fall in saved ${room(part.room)} (${part.other_px2} px\u00b2 overlap with other targets)`).join('; '):'')+
      (step.detached_pieces?`; ${step.detached_pieces} detached piece(s) placed by target geometry, not verified on the robot`:'')+
      (step.cut_piece_counts?.some(n=>n>1)?`; assumes firmware groups ${step.cut_piece_counts.join(' + ')} cut pieces into two outputs`:'')+
      (step.lines.length?'.':'. Map overlay exceeds preview limits.')));
    this.q('recovery-sequence-blocks-title').hidden=!blockers.length;
    const blockerName=item=>item.segment||'Unsegmented floor';
    const checkName=reason=>({no_shared_edge_to_primary:'No shared edge connects this fragment to the largest fragment',
      crosses_area:'The tested cut would cross a target room',
      no_straight_transition:'No straight target transition was found',
      rounding_moves_boundary:'Rounding moves the target boundary',
      no_joined_stroke:'No straight candidate spanned the two intended components',
      focus_room_not_separated:'The tested cut did not isolate the missing room on its own',
      additional_detached_uncertainty:'Other detached floor could not be verified for the placement review',
      detached_grid_outline_mismatch:'Detached floor is modeled at cell centres only; the saved outline still differs and no merge is proposed for this room',
      incomplete_target:'Could not verify complete coverage by the proposed fragments'}[reason]||FIRST_EDIT_CHECKS[reason]||reason);
    list('recovery-sequence-blocks',blockers.map(item=>`${blockerName(item)}: ${item.px2} px\u00b2; `+
      `${item.rooms.map(room).join(' + ')||'no target room'}. `+item.checks.map(({reason,count,cell})=>
        checkName(reason)+(count>1?` (${count} ${reason==='no_straight_transition'?'components':'trials'})`:'')+
        (cell?` (grid row ${cell.row}, column ${cell.column})`:'')).join('; ')+
      (item.polygons.length?'.':'. Map overlay exceeds preview limits.')+
      (item.rejections?.samples?.some(trial=>trial.conditional_detached)?' See Conditional room-first trial in Show on map.':'')+
      (item.rejections?.samples?.some(trial=>trial.rounding_review)?' See Nearby endpoint review in Show on map.':'')+
      (item.rejections?.omitted?` ${item.rejections.omitted} rejected check(s) omitted from the map selector.`:'')));
    const selected=select.value||'';
    const inspections=blockers.flatMap(item=>(item.rejections?.samples||[]).map(trial=>({item,trial})));
    const followups=inspections.flatMap(({item,trial})=>(trial.conditional_detached?.outcomes||[])
      .filter(outcome=>outcome.followup).map(({placement,followup,state})=>({item,placement,state,trial:followup})));
    const alternativeName=trial=>trial.rounding_review?'Nearby endpoint review':trial.conditional_detached?'Conditional room-first trial':
      trial.alternative==='joined'?'Joined trial':trial.alternative==='focus'?'Room-first trial':'';
    const choices=[option('','Saved target outlines'),
      ...(final.length?[option('final','Projected rooms (resolved only)')]:[]),
      ...steps.flatMap((step,i)=>step.lines.length?[option(`s${i}`,`Step ${i+1}: ${kind(step)} ${step.inputs.join(' + ')}`)]:[]),
      ...blockers.flatMap((item,i)=>item.polygons.length?[option(`b${i}`,`Unresolved: ${blockerName(item)}`)]:[]),
      ...inspections.map(({item,trial},i)=>option(`r${i}`,
        `${blockerName(item)} — ${alternativeName(trial)||(trial.stroke?'Rejected cut':'No cut')} · component ${trial.component} · ${checkName(trial.reason)} [${i+1}]`)),
      ...followups.map(({item,placement,trial},i)=>option(`f${i}`,
        `${blockerName(item)} \u2014 Placement ${placement} follow-on ${trial.stroke?'cut':'check'} \u00b7 `+
        `component ${trial.component} \u00b7 ${checkName(trial.reason)}`))];
    select.replaceChildren(...choices);
    select.value=choices.some(choice=>choice.value===selected)?selected:'';
    this.q('recovery-sequence-options').hidden=choices.length===1;
    note.textContent='';
    if(!box.open||!select.value)return null;
    if(select.value==='final'){
      note.textContent='Consecutive labels follow the target room order. Only rooms resolved in the model are shown; '+
        'these are not robot room numbers or a read-back.';
      this.q('recovery-map').setAttribute('aria-label','Projected resolved rooms with consecutive display labels');
      return {projected:new Map(final.map(item=>[item.room,item])),number:new Map(final.map((item,i)=>[item.room,i+1]))};
    }
    if(select.value.startsWith('s')){
      const step=steps[Number(select.value.slice(1))];
      note.textContent=step.kind==='divide'?'Cyan: proposed finite divide stroke.':'Gold: shared edge to remove in the simulated merge.';
      this.q('recovery-map').setAttribute('aria-label',`Target outlines and ${kind(step).toLowerCase()} step ${Number(select.value.slice(1))+1}`);
      return {step};
    }
    if(select.value.startsWith('r')||select.value.startsWith('f')){
      const followup=select.value.startsWith('f');
      const {item,trial,placement,state}=(followup?followups:inspections)[Number(select.value.slice(1))];
      const label=`${blockerName(item)}, component ${trial.component}`;
      let text=`${label}: ${checkName(trial.reason)}. Target rooms here: ${trial.rooms.map(room).join(' + ')}. `;
      if(followup){
        text=`Placement ${placement} \u2014 representative failed follow-on check on modeled output ${trial.initial_output}`+
          (trial.prior_divides?` after ${trial.prior_divides} further divide(s) along that output`:'')+`. ${text}`;
        if(state==='limited')text+='This placement reached a search limit. ';
        if(trial.component_key)text+=`Connected floor key: ${trial.component_key}. `;
        if(trial.component_polygons?.length)text+='Orange outlines the connected floor examined. ';
        const endpoints=points=>points.map(({x,y})=>`(${x.toFixed(3)}, ${y.toFixed(3)})`).join(' to ');
        if(trial.stroke)text+=`Original stroke: ${endpoints(trial.stroke)} px. `;
        if(trial.rounded)text+=`Rounded stroke: ${endpoints(trial.rounded)} px. `;
      }
      if(trial.alternative==='joined')text+=followup?'Joined stroke across disconnected floor. ':`Joined trial with component ${trial.target_component}. `;
      if(trial.alternative==='focus')text+=`Room-first trial to isolate ${room(trial.focus_room)}. `;
      if(trial.conditional_detached){
        text+='Cut here: '+(trial.rounded?'cyan shows the rounded finite stroke; white dashes show the original.':
          'white dashes show the finite stroke (unchanged at endpoint rounding).');
      }else if(trial.stroke){
        text+='White dashes: attempted stroke.'+(trial.rounded?' Cyan: stroke after endpoint rounding; it may overlap the white line.':'')+
          (trial.stage==='rounded'?' Check reached the rounded-stroke stage.':' Rejected before endpoint rounding.');
      }else if(followup){
        text+='No stroke was recorded for this check.';
      }else if(!trial.alternative){
        text+='No stroke was generated for this component; '+(trial.component_polygons?.length?'orange outlines the floor examined.':'the floor outline is not shown.');
      }
      if(trial.crossings?.length)text+=' Red: part of the stroke crossing other floor.';
      if(trial.cell)text+=` Grid row ${trial.cell.row}, column ${trial.cell.column}.`;
      const describeGrid=(grid,examples=false)=>{
        if(!grid)return 'not recorded';
        const reason=grid.reason==='grid_alignment'?'the two modeled sides could not be matched':grid.reason?checkName(grid.reason):'';
        const counts=Object.hasOwn(grid,'compared')?`${grid.changed??'unknown'} changed cell owner(s), `+
          `${grid.ambiguous??'unknown'} ambiguous centre(s), ${grid.partial??'unknown'} affected partial cell(s)`:'no counts';
        const labels={changed:'changed owner',ambiguous:'ambiguous centre or ownership',partial:'affected clipped cell'};
        const marks=examples?Object.entries(grid.examples||{}).map(([kind,{row,column}])=>
          `; example ${labels[kind]} at row ${row}, column ${column}`).join(''):'';
        return `${grid.status}: ${counts}${reason?`; ${reason}`:''}${marks}`;
      };
      if(trial.grid_evidence)for(const [stage,grid] of Object.entries(trial.grid_evidence)){
        text+=` ${stage==='rounded'?'Rounded':'Unrounded'} stroke floor-grid comparison: ${describeGrid(grid,true)}.`;
      }
      if(trial.ownership){
        const {status,patches}=trial.ownership;
        if(patches.length){
          if(followup&&status==='split_rooms')text+=` Saved rooms split by this stroke: ${[...new Set(patches.map(p=>p.room))].map(room).join(' + ')}.`;
          text+=status==='wrong_side'?' Magenta: wrong-side floor under the least-mismatch alignment to the saved target.':
            ' Magenta and lavender: floor from the same target room on opposite sides; no output owner was inferred.';
          text+=' '+patches.map(p=>`${room(p.room)}: ${p.px2} px² (modeled side ${p.side})`).join('; ')+'.';
        }else{text+=' No wrong-side patch could be isolated for this check.';}
      }
      if(trial.detached){
        const piece=trial.detached;
        const why={stroke_crosses_piece:'the cut also crosses this piece',mixed_target_rooms:'the piece overlaps multiple saved target rooms',
          target_absent_from_outputs:'the piece is entirely in one saved target room that is absent from both candidate outputs',
          no_target_room:'the piece has no saved target room overlap',inexact_coverage:'one candidate output could not account for the entire piece'};
        text+=` First blocking detached piece: component ${piece.number}, ${piece.px2} px²`+
          (piece.polygons.length?' (amber dashes)':'')+`; ${why[piece.status]}. `+
          (piece.rooms.length?`Saved overlap: ${piece.rooms.map(p=>`${room(p.room)} (${p.px2} px²)`).join(' + ')}. `:'')+
          `Candidate outputs: ${piece.outputs_rooms.map(group=>group.map(room).join(' + ')).join(' / ')}.`;
        if(piece.largest_overlap_absent_room&&piece.status!=='target_absent_from_outputs'){
          text+=` The largest saved overlap, ${room(piece.largest_overlap_absent_room)}, is absent from both outputs.`;
        }
        if(piece.cell_centres){
          const cells=piece.cell_centres;
          text+=` Native floor cell centres (${cells.total}): ${cells.rooms.map(row=>`${room(row.room)} (${row.count})`).join(' + ')}; ${cells.ambiguous} ambiguous or unassigned.`;
        }
        const grid=piece.cell_marks;
        if(grid?.marks.length){
          if(grid.marks.some(mark=>mark.kind==='minority'))text+=' Lime squares: competing saved room cell centres.';
          if(grid.marks.some(mark=>mark.kind==='ambiguous'))text+=' Orange squares: ambiguous or unassigned cell centres.';
          if(grid.marks.length<grid.mark_count)text+=` Showing ${grid.marks.length} of ${grid.mark_count} marked cells.`;
        }
      }
      if(trial.conditional_detached){
        const review=trial.conditional_detached;
        const list=review.pieces.map(p=>`component ${p.number}${p.polygons.length?` (amber C${p.number})`:''}: `+
          `${room(p.room)}, ${p.cells} cells, ${p.px2} px\u00b2`);
        text+=` Detached pieces (not cut; native assignment unknown): ${list.join('; ')}.`;
        if(review.blocked_components?.length){
          text+=` No placements evaluated: other unverified detached component(s) ${review.blocked_components.join(', ')}.`;
        }else if(review.scope_limit){
          text+=` Conditional search limit reached; none of ${review.total_placements} placements were evaluated.`;
        }else{
          if(review.grid_only)text+=' Initial cut matches cell centres only, not the exact outline.';
          const n=review.outcomes.filter(b=>b.state==='path_found').length;
          const incomplete=review.outcomes.filter(b=>b.state==='limited').length;
          text+=` Modeled follow-on Divide path: ${n} of ${review.outcomes.length} evaluated placements`+
            ` (${review.total_placements} total; ${review.not_evaluated} not evaluated`+
            (incomplete?`; ${incomplete} follow-on search(es) incomplete`:'')+').';
          if(review.not_evaluated!=='0')text+=' All placements other than those listed below were not evaluated.';
          const outputs=review.outputs_rooms.map((group,i)=>`output ${i+1} (${group.map(room).join(' + ')})`);
          for(const b of review.outcomes){
            const allocation=b.components_by_output.map((pieces,i)=>
              `${outputs[i]}: ${pieces.length?pieces.map(c=>`C${c}`).join(' + '):'none'}`);
            text+=` Placement ${b.placement} [${allocation.join('; ')}]: `;
            if(b.state==='path_found'){
              text+=`${b.divides.length} follow-on Divide(s) to produce single-target fragments. `+
                b.divides.map(d=>`${d.outputs_rooms.map(group=>group.map(room).join(' + ')).join(' / ')}${d.grid_only?' (cell centres only)':''}`).join('; ')+'.';
            }else{
              text+=(b.state==='limited'?'Search limit reached':'No follow-on path found in the model')+
                (b.blocked_rooms?.length?` for ${b.blocked_rooms.map(room).join(' + ')}`:'')+
                (b.reason?` (${checkName(b.reason)})`:'')+'.';
              if(b.followup){
                const cut=b.followup;
                const split=cut.ownership?.status==='split_rooms'?[...new Set(cut.ownership.patches.map(p=>p.room))]:[];
                text+=` Follow-on check: output ${cut.initial_output}, component ${cut.component}`+
                  (cut.component_key?` (floor key ${cut.component_key})`:'')+
                  (split.length?`; split saved ${split.map(room).join(' + ')}`:'')+
                  '. Select its placement entry in Show on map.';
              }else{
                text+=' No representative cut or component was recorded.';
              }
            }
          }
        }
        text+=' A fresh native read-back would have to verify the cut and identify the output holding each intact piece. '+
          'Not counted as a proposed edit, Merge, or resolved room.';
      }
      let roundingLine=null;
      if(trial.rounding_review){
        const review=trial.rounding_review;
        if(review.unavailable){
          text+=` Nearby endpoint review unavailable: ${checkName(review.unavailable)}.`;
        }else{
          const format=ends=>ends?.map(p=>`(${p.join(', ')})`).join(' to ')||'unavailable';
          const passed=review.trials.filter(result=>result.state==='segment_match');
          const complete=passed.filter(result=>result.continuation?.state==='path_found');
          const highlighted=(complete[0]||passed[0]);
          roundingLine=highlighted?.line||null;
          text+=` Nearby endpoint review (read-only). Original encoded endpoints: ${format(review.original_endpoints_mm)} mm. `+
            `Tested ${review.trials.length} of ${review.available_pairs} nearby pairs (cap ${review.max_pairs}); `+
            `${passed.length} passed whole-segment checks; ${complete.length} reached single-target fragments in the model.`+
            (review.limited?' Endpoint search reached a limit.':'')+
            (roundingLine?' Green dashes: one whole-segment match, not a proposed Divide.':'');
          if(!trial.grid_evidence?.rounded)text+=' No rounded floor-grid comparison was recorded for the original stroke.';
          for(const result of review.trials){
            text+=` ${format(result.endpoints_mm)} mm${result===highlighted&&roundingLine?' (green)':''}: `;
            if(result.state==='segment_match'){
              const next=result.continuation;
              text+=(result.grid_only?'whole segment matches at cell centres only':'whole segment matches the exact outlines')+
                (result.focus_room?` using the room-first check for ${room(result.focus_room)}`:'')+'; '+
                (next.state==='path_found'?(next.divide_count?`${next.divide_count} follow-on Divide(s) modeled`:'no further Divide needed')+
                  (next.grid_only?' (cell-centre match in the follow-on path)':''):
                  next.state==='limited'?'follow-on search incomplete':'no follow-on path found in the bounded model')+
                (next.reason?` (${checkName(next.reason)})`:'')+
                (next.blocked_rooms?.length?` for ${next.blocked_rooms.map(room).join(' + ')}`:'')+'.';
            }else{
              text+=(result.component_match?`connected floor passed (${result.component_match==='grid_only'?'cell centres only':'exact outline'}); `:'')+
                (result.state==='limited'?'check incomplete':'rejected')+` (${checkName(result.reason)}`+
                (result.blocking_component?`; detached component ${result.blocking_component}`:'')+').';
              if(result.grid_evidence?.rounded&&!result.component_match){
                text+=` Rounded grid: ${describeGrid(result.grid_evidence.rounded)}.`;
              }
            }
          }
          text+=' These checks apply only to this segment, not the whole map. No result enters the plan.';
        }
      }
      note.textContent=text+(trial.geometry_omitted?' Some geometry exceeds overlay limits.':'')+
        (trial.geometry_unavailable?' Some geometry could not be drawn.':'')+' Diagnostic only; nothing was sent.';
      this.q('recovery-map').setAttribute('aria-label',`Target outlines and ${followup?`placement ${placement} follow-on check`:
        trial.rounding_review?'nearby endpoint diagnostic':trial.conditional_detached?'conditional room-first trial':'rejected-cut diagnostics'} for ${label}`);
      return {rejection:trial,roundingLine};
    }
    const blocker=blockers[Number(select.value.slice(1))];
    note.textContent='Orange: the selected unresolved floor. The highlight is not an ownership assignment.';
    this.q('recovery-map').setAttribute('aria-label','Target outlines and selected unresolved floor');
    return {blocker};
  }
  _canCheckNative(){
    return this._robotReady()&&this._data?.published_revision>0&&!this.mode&&!this.pending&&!this.review;
  }
  async _checkNative(){
    const status=(text,error=false)=>this._nativeStatus('native-check-status',text,error);
    if(!this._canCheckNative()){
      status('Sync preflight is unavailable for the current editor state. Use Native Map Diagnostics.',true);
      return;
    }
    this._nativeReport=null;this._showNativeLine=false;this._nativeTrial=null;
    status('Reading the active Roborock map and room names. No changes will be sent.');
    const gen=this._generation;
    try{
      await this._perform(async()=>{
        try{
          const report=await withNativeReadDeadline(()=>this._robotRequest('native_preflight',
            {published_revision:this._data.published_revision}));
          return ()=>{
            this._nativeReport=report;
            status('Native sync check complete. The published layout and the robot are unchanged.');
          };
        }catch(err){
          return ()=>status(`${err?.message||'Sync preflight failed.'} Use Native Map Diagnostics for the current map.`,true);
        }
      });
    }catch{
      if(gen===this._generation){
        this._busy=false;this._nativeReport=null;this.q('native-check').disabled=!this._canCheckNative();
        status('The editor could not display the sync check. Use Native Map Diagnostics.',true);
      }
    }
  }
  async _checkLanSession(){
    if(!this._canCheckNative())return;
    this._lanSession=null;
    await this._perform(async()=>{
      const result=await this._hass.callWS({type:'vacuum_manager/room_layout/lan_session'});
      if(result.build_id!==ROOM_BUILD)throw new Error('Room editor and backend builds do not match. Reload Home Assistant.');
      return ()=>{this._lanSession=result.state;};
    });
  }
  async _testLanRpc(){
    if(!this._canCheckNative())return;
    const running={state:'running'};
    this._lanRpc=running;
    await this._perform(async()=>{
      const result=await this._hass.callWS({type:'vacuum_manager/room_layout/lan_rpc',build_id:ROOM_BUILD});
      if(result.build_id!==ROOM_BUILD)throw new Error('Room editor and backend builds do not match. Reload Home Assistant.');
      return ()=>{this._lanRpc=result;};
    });
    if(this._lanRpc===running){this._lanRpc={state:'no_result'};this._render();}
  }
  _renderLanRpc(){
    this.q('native-lan-rpc').disabled=!this._canCheckNative();
    const result=this._lanRpc;
    const messages={
      running:'Testing one read-only get_status request over LAN…',
      not_connected:'No direct LAN connection was available. No request was sent.',
      unsupported:'The installed Roborock version or channel is unsupported. No request was sent.',
      busy:'Another LAN test is running. This click did not send a request.',
      not_sent:'The probe stopped before sending a request.',
      disconnected:'The direct LAN connection closed or changed after one send attempt.',
      invalid_reply:'A matching LAN reply arrived, but it did not contain valid status.',
      timeout:'No matching LAN status came back before the timeout.',
      send_failed:'The LAN send attempt failed. Delivery was not confirmed.',
      no_result:'No LAN-test result is available.'
    };
    const matched=result?.state==='matched'&&result.send_attempts===1&&
      Number.isInteger(result.request_id)&&result.request_id>0&&result.request_id===result.reply_id;
    const message=matched?`LAN RPC passed: one get_status request, matching status reply (ID ${result.request_id}).`:
      result&&Object.hasOwn(messages,result.state)?messages[result.state]:
      result?'No verified LAN-test result.':'Sends one read-only get_status request over the existing LAN connection.';
    this.q('native-lan-rpc-status').textContent=message+(result?.send_attempts===1?
      ' No retry or MQTT fallback. Divide was not sent.':'');
  }
  _canTestNativeDivide(){
    const lan=this._lanRpc,report=this._nativeReport;
    return Boolean(this._data?.live_divide_enabled===true&&this._canCheckNative()&&this._data?.published&&!this.dirty&&
      !this._divideTest&&!this._data.native_divide_test&&!report?.native_divide_test&&
      report?.revision===this._data.published_revision&&report?.divide_test_stamp&&
      report.split_dry_run?.status==='ready'&&lan?.state==='matched'&&lan.send_attempts===1&&
      Number.isInteger(lan.reply_id)&&lan.reply_id===lan.request_id);
  }
  async _testNativeDivide(){
    if(!this._canTestNativeDivide())return;
    const report=this._nativeReport,dry=report.split_dry_run;
    if(!window.confirm(`Send ONE real Divide to the docked Roborock? This changes its native map.\n\n`+
      `Map flag ${dry.map_flag}, V1 index ${dry.map_index}, layout ${dry.published_revision}, segment ${dry.segment}\n`+
      `${dry.endpoints_mm.map(point=>`(${point.join(', ')})`).join(' → ')} mm\n\n`+
      'Keep the vacuum docked and do not switch maps, run cleaning, or edit rooms from another app. No automatic retry.'))return;
    const running={state:'running'};
    this._divideTest=running;
    const gen=this._generation;
    await this._perform(async()=>{
      const result=await this._robotRequest('native_divide_test',{build_id:ROOM_BUILD,
        published_revision:dry.published_revision,divide_test_stamp:report.divide_test_stamp,confirmation:'SEND ONE DIVIDE'});
      return ()=>{this._divideTest=result;this._nativeReport=null;this._showNativeLine=false;};
    });
    if(gen===this._generation&&this._divideTest===running){this._divideTest={state:'no_result'};this._render();}
  }
  _renderDivideTest(){
    this.q('native-divide-test').hidden=this._data?.live_divide_enabled!==true;
    this.q('native-divide-test').disabled=!this._canTestNativeDivide();
    const result=this._divideTest||this._data?.native_divide_test||this._nativeReport?.native_divide_test;
    let text=this._data?.live_divide_enabled===true?
      'Dock the vacuum, run Test LAN RPC and Check native sync, and review the exact Divide. This test can send once per installation.':
      'Live Divide is paused in this release.';
    if(result?.state==='running')text='Revalidating the map, testing one Divide, and reading the native map back. Keep the vacuum docked.';
    else if(result?.state==='pending'||result?.state==='no_result')text='No completed receipt is available. Reload the editor and inspect the native map; do not resend.';
    else if(result?.status==='not_sent')text='The Divide was not sent. Reload and recheck the map and LAN session.';
    else if(result?.state==='complete'){
      const readback=result.readback;
      const replies={accepted:'terminal OK',refused:'terminal refusal',unknown:'no recognized terminal reply'};
      const maps={unchanged:'fresh map unchanged',unexpected:'unexpected native boundary or segment change',
        map_changed:'read-back reported a map change',
        footprint_changed:'same map, changed footprint; split not confirmed',unavailable:'fresh map could not be verified'};
      const boundaries={equivalent:'matches on compared floor',changed:'differs',ambiguous:'ambiguous'};
      const map=readback.state==='verified'?`intended split verified on the robot as segments ${readback.segments.join(' and ')} (${readback.cells_compared} floor cells checked)`:
        readback.state==='split_observed'?`two segments observed (${readback.segments.join(' and ')})`+
          (readback.comparison_scope==='common_floor'?' on shared floor; footprint changed':'')+
          `; boundary ${boundaries[readback.boundary]||'not verified'}. Still unconfirmed`:
        maps[readback.state]||'map outcome unknown';
      text=`One LAN Divide send attempt (RPC ID ${result.request_id}); ${result.retry_ack_seen?'retry acknowledgment seen; ':''}`+
        `${replies[result.status]||result.status}${result.error_code?` (${result.error_code})`:''}. Read-back: ${map}. No resend or MQTT write fallback.`;
    }
    this.q('native-divide-result').textContent=text;
  }
  _canInspectNativeGeometry(){
    return Boolean(this._nativeReport&&this._data?.published&&!this.dirty&&this._canCheckNative());
  }
  _canShowNativeLine(){
    return this._canInspectNativeGeometry()&&Boolean(this._nativeReport.first_edit?.candidate?.lines?.length);
  }
  _trialDifferences(trial){
    const output=[];
    const evidence=[['Unrounded stroke',trial.published_grid_comparison],['Rounded stroke',trial.grid_comparison]];
    for(const [caption,grid] of evidence){
      if(!grid)continue;
      if(grid.status==='outside_scope')output.push(`${caption}: grid equivalence blocked; the stroke crosses the selected segment boundary.`);
      else if(grid.status==='equivalent')output.push(`${caption}: Grid-equivalent to published ownership on the checked floor: `+
        '0 changed floor-cell owners, 0 ambiguous centres, 0 affected partial cells.'+
        (!trial.grid_preview_verified&&caption==='Rounded stroke'?' Exact boundary check still blocked.':''));
      else if(grid.status==='unavailable')output.push(`${caption}: floor-grid comparison unavailable. The exact boundary check remains blocked.`);
      else output.push(`${caption}: ${grid.changed==null?'changed count unavailable':`${grid.changed} changed floor-cell owner(s)`}, `+
        `${grid.ambiguous} ambiguous centre(s), ${grid.partial==null?'partial-cell count unavailable':`${grid.partial} affected partial cell(s)`}.`);
    }
    if(trial.grid_preview_verified)output.push('Grid-verified preview candidate. All detached pieces are kept whole with their published Space. Exact polygon equality is not asserted.');
    const ownership=trial.ownership_difference;
    if(ownership){
      if(ownership.status!=='measured')output.push('Published ownership disagreement could not be drawn unambiguously.');
      else for(const patch of ownership.patches){
        output.push(`${patch.published.join(' + ')} → ${patch.proposed.join(' + ')}: ${Number(patch.area_px2.toPrecision(5))} map px² on the wrong side`+
          (patch.omitted?' (outline omitted for complexity).':'.'));
      }
    }
    return output.join(' ');
  }
  _trialSummary(trial){
    const pos=({x,y})=>`(${Number(x.toFixed(2))}, ${Number(y.toFixed(2))})`;
    const [a,b]=trial.endpoints;
    const spans=trial.span_count==null?'Crossed floor unavailable':`${trial.span_count} interior floor span(s)`;
    const component=trial.failed_component?`from checked component ${trial.failed_component} of ${trial.checked_components}`:
      trial.checked_components>1?`across ${trial.checked_components} checked components`:'from the checked component';
    const pieces=trial.piece_count==null?'piece count unavailable':`${trial.piece_count} piece(s) ${component}`;
    const prior=trial.piece_count==null&&trial.published_piece_count!=null?
      ` (published stroke produced ${trial.published_piece_count})`:'';
    const groups=trial.published_side_piece_counts?.map((count,i)=>
      `${trial.published_space_groups?.[i]?.join(' + ')||`Zone ${i+1}`}: ${count} floor piece(s)`);
    const grouped=groups?` Published grouping: two zones (${groups.join(' / ')}).`:'';
    const step=STROKE_STEPS[trial.error_step];
    const stage=trial.stage==='rounded'?'rounded':'published';
    const caption=trial.joined?`Joined ${stage}`:stage[0].toUpperCase()+stage.slice(1);
    return `${caption} stroke: A ${pos(a)} → B ${pos(b)} (map pixels). `+
      `${spans}, ${pieces}${prior}.${grouped} `+
      (trial.reason?(FIRST_EDIT_CHECKS[trial.reason]||trial.reason):'Connected-floor geometry passed.')+
      (step?` Step: ${step}.`:'')+
      (trial.cell?` (grid row ${trial.cell.row}, column ${trial.cell.column})`:'')+
      (trial.grid_comparison||trial.published_grid_comparison||trial.ownership_difference?` ${this._trialDifferences(trial)}`:'');
  }
  _drawNativeDifferences(trial,sketch){
    const legend=[];
    for(const grid of [trial.published_grid_comparison,trial.grid_comparison])if(grid?.marks?.length){
      for(const mark of grid.marks){
        const color=mark.kind==='changed'?'#e11d48':'#f97316';
        const cell=svg('rect');
        for(const [key,value] of Object.entries({x:mark.x,y:mark.y,width:grid.cell_size,height:grid.cell_size,
          fill:color,'fill-opacity':.5,stroke:color,'stroke-width':1.5,'vector-effect':'non-scaling-stroke'}))cell.setAttribute(key,value);
        sketch.append(cell);
      }
      legend.push('Red marks changed owners; orange marks ambiguous or partial cells.');
      const counted=(grid.changed||0)+(grid.ambiguous||0)+(grid.partial||0);
      if(grid.marks.length<counted)legend.push(`Showing ${grid.marks.length} sampled marks.`);
    }
    const polygons=(trial.ownership_difference?.patches||[]).flatMap(patch=>patch.polygons);
    if(polygons.length){
      sketch.append(this._path(polygons,'#d946ef',.56,false));
      legend.push('Magenta marks published floor on the wrong proposed side.');
    }
    return legend.join(' ');
  }
  _drawNativeTrial(trial,sketch){
    sketch.append(this._mapLine(trial.endpoints,'#202020',6,false),this._mapLine(trial.endpoints,'#fff',3,true));
    for(const span of trial.crossings)sketch.append(this._mapLine(span,'#ffcc40',4,false));
    const differenceLegend=this._drawNativeDifferences(trial,sketch);
    const radius=Math.min(...this._size)*.012;
    for(const [i,p] of trial.endpoints.entries()){
      const dot=svg('circle');dot.setAttribute('cx',p.x);dot.setAttribute('cy',p.y);dot.setAttribute('r',radius);
      dot.setAttribute('fill','#53e6ff');dot.setAttribute('stroke','#173741');
      const text=svg('text');text.setAttribute('x',p.x+radius);text.setAttribute('y',p.y-radius);
      text.setAttribute('fill','#173741');text.setAttribute('stroke','#fff');text.setAttribute('paint-order','stroke');
      text.setAttribute('font-size',radius*2);text.textContent=i?'B':'A';sketch.append(dot,text);
    }
    const notice=this.q('native-overlay-notice');notice.hidden=false;
    const legend=trial.span_count==null?'Endpoints only; crossed floor could not be measured.':
      trial.span_count>trial.crossings.length?`Gold shows ${trial.crossings.length} of ${trial.span_count} crossed floor spans.`:
      trial.crossings.length?'Gold marks the crossed floor.':'The stroke crossed no interior floor.';
    notice.textContent=[this._trialSummary(trial),legend,differenceLegend,'Read-only preview.'].filter(Boolean).join(' ');
  }
  _showNativeAttempt(attempt,button){
    if(!this._canInspectNativeGeometry())return;
    const selected=this._nativeTrial!==attempt;
    this._nativeTrial=selected?attempt:null;this._showNativeLine=false;
    this.q('native-show-line').setAttribute('aria-pressed','false');
    this.q('native-show-line').textContent='Show candidate edge on map';
    for(const other of this.q('native-segments').querySelectorAll?.('[data-stroke]')||[]){
      other.setAttribute('aria-pressed','false');other.textContent='Show stroke on map';
    }
    button.setAttribute('aria-pressed',String(selected));button.textContent=selected?'Hide stroke on map':'Show stroke on map';
    this._drawRobot();
    if(selected)this.q('map').scrollIntoView?.({block:'nearest'});
  }
  _renderFirstEdit(report){
    const diagnostic=report.first_edit, candidate=diagnostic?.candidate;
    const show=this.q('native-show-line');show.hidden=!this._canShowNativeLine();
    show.setAttribute('aria-pressed',String(!show.hidden&&Boolean(this._showNativeLine)));
    show.textContent=this._showNativeLine?'Hide candidate edge':'Show candidate edge on map';
    const segments=this.q('native-segments');segments.replaceChildren();
    for(const {segment,protected:keep,components,overlaps,checks,attempts=[]} of diagnostic?.segments||[]){
      const row=document.createElement('li'), details=document.createElement('details'), summary=document.createElement('summary');
      const label=segment==null?'Unsegmented floor':`Segment ${segment}`;
      summary.textContent=`${label}${keep?' — protected exact match':''} · ${components} floor piece(s)`+
        (overlaps.length?` · ${overlaps.map(a=>a.name).join(', ')}`:'');
      details.append(summary);
      const entries=document.createElement('ul');
      for(const a of overlaps){
        const item=document.createElement('li');
        item.textContent=`${a.name}: ${a.segment_percent}% of this floor, ${a.space_percent}% of the published Space`;
        entries.append(item);
      }
      for(const {reason,count,cell} of checks){
        const item=document.createElement('li');
        item.textContent=(FIRST_EDIT_CHECKS[reason]||reason)+
          (cell?` (example: grid row ${cell.row}, column ${cell.column})`:'')+(count>1?` — ${count} occurrences`:'');
        entries.append(item);
      }
      for(const [i,attempt] of attempts.entries()){
        const item=document.createElement('li');item.append(`Stroke ${i+1}: ${this._trialSummary(attempt)} `);
        const button=document.createElement('button');button.type='button';button.dataset.stroke='';
        button.disabled=!this._canInspectNativeGeometry();
        button.setAttribute('aria-pressed',String(attempt===this._nativeTrial&&!button.disabled));
        button.textContent=attempt===this._nativeTrial&&!button.disabled?'Hide stroke on map':'Show stroke on map';
        button.onclick=()=>this._showNativeAttempt(attempt,button);item.append(button);entries.append(item);
      }
      details.append(entries);row.append(details);segments.append(row);
    }
    const kept=candidate?.detached_kept||0,unresolved=candidate?.detached_unresolved||0;
    const detached=kept+unresolved, joined=candidate?.trace?.checked_components||0;
    this.q('native-first').textContent=candidate?
      (candidate.verification==='grid'?'Grid-verified preview candidate. ':'')+
      `${candidate.kind==='split'?'Divide':'Merge'} robot segment(s) ${candidate.segments.join(' + ')}. `+
      (candidate.completed.length?`${detached||joined>1?'Projected exact Spaces':'Would complete'}: ${candidate.completed.join(', ')}. `:'')+
      (joined>1?`One stroke across ${joined} connected floor components; two projected Space groups. `:'')+
      (detached?`The checked floor covers ${candidate.checked_percent}% of the segment. `+
        `${kept} detached piece(s) kept whole in the preview. `:'')+
      (unresolved?`${unresolved} detached piece(s) have unresolved native ownership. Connected-floor preview only; no exact whole-Space match is claimed. `:
        kept?'Detached piece ownership is modeled from the published layout and would need robot-map read-back. ':'')+
      `Affected Spaces: ${candidate.groups.map(names=>names.join(' + ')).join(' / ')}. `+
      (candidate.needs_followup_split?'This merge would prepare a later divide, not finish these Spaces. ':'')+
      'No matched segment is included. Geometry only; firmware acceptance is unverified.':
      report.status==='matches'?'No boundary edit needed.':
      `No exact or grid-verified first preview found${diagnostic?.limited?' within the search limit':''}. Expand a segment to see its overlaps and rejected checks.`;
  }
  _renderSplitDryRun(report){
    const preview=report.split_dry_run;
    const section=this.q('native-split-dry-run'), payload=this.q('native-split-payload'), note=this.q('native-split-note');
    section.hidden=!preview;
    const ready=preview?.status==='ready'&&preview.sent===false&&preview.published_revision===report.revision;
    payload.hidden=note.hidden=!ready;
    payload.textContent='';note.textContent='';
    if(!ready){
      this.q('native-split-context').textContent=preview?.reason||'No divide payload was prepared for this report.';
      return;
    }
    const [a,b]=preview.endpoints_mm;
    const index=preview.map_index==null?'':` · V1 map index ${preview.map_index}`;
    this.q('native-split-context').textContent=`Active map flag ${preview.map_flag}${index} · published layout ${preview.published_revision} · `+
      `native segment ${preview.segment} (${preview.verification==='grid'?'grid-verified':'exact geometry'}). `+
      `A = (${a.join(', ')}) mm; B = (${b.join(', ')}) mm.`;
    payload.textContent=JSON.stringify(preview.payload,null,2);
    note.textContent='Display only. The wrapped payload was not sent. The active map flag and layout revision are context, not split parameters. '+
      'Firmware acceptance and the Home Assistant final-reply path are unverified. ["retry"] is an acknowledgement, not a final result.';
  }
  _renderNative(){
    this.q('native-sync').hidden=!this._data?.published_revision;
    this.q('native-check').disabled=!this._canCheckNative();
    this.q('native-lan-check').disabled=!this._canCheckNative();
    this._renderLanRpc();
    this._renderDivideTest();
    const lanMessages={
      connected:'Home Assistant reports a direct LAN session to this vacuum.',
      not_connected:'Home Assistant does not currently report a direct LAN session to this vacuum.',
      unavailable:'This build could not read the direct LAN session state.'
    };
    const lan=this.q('native-lan-status');
    lan.textContent=this._lanSession?
      `${Object.hasOwn(lanMessages,this._lanSession)?lanMessages[this._lanSession]:lanMessages.unavailable} `+
      'This check did not send a robot command or verify RPC replies or Divide acceptance.':
      'Check Home Assistant’s existing LAN session without sending a robot command.';
    const report=this._nativeReport;
    this.q('native-report').hidden=!report;
    if(!report)return;
    this._renderFirstEdit(report);
    this._renderSplitDryRun(report);
    const descriptions={matches:'Boundaries already match.',planned:'A complete boundary change was simulated.',
      partial:'Only part of the boundary change could be simulated.',blocked:'No complete boundary change was verified.'};
    const candidate=report.first_edit?.candidate?' A first edit was found independently of the full simulation.':'';
    this.q('native-summary').textContent=`Published layout ${report.revision}: ${report.robot_count} robot segments / `+
      `${report.target_count} published Spaces. ${descriptions[report.status]||''}${candidate} `+
      'This check does not send robot or server edits.'+
      (report.prior_write_unconfirmed?' A prior robot write is still marked unconfirmed.':'');
    const areas=this.q('native-areas');areas.replaceChildren();
    for(const {area_name,segments,current_name} of report.area_matches){
      const row=document.createElement('li');
      const detail=segments.length===1?`exact segment ${segments[0]}; ${current_name?
        `reported name: ${current_name}${current_name===area_name?' (matches)':' (differs)'}`:'no name reported'}`:
        segments.length?`spans segments ${segments.join(', ')}; not a one-room naming match`:'no exact native match';
      row.textContent=`${area_name}: ${detail}`;areas.append(row);
    }
    const steps=this.q('native-steps');steps.replaceChildren();
    for(const step of report.steps){
      const row=document.createElement('li');
      row.textContent=`${step.kind==='split'?'Divide':'Merge'} ${step.inputs.join(' + ')} → ${step.outputs.join(' + ')}`+
        ` (${step.groups.map(group=>group.join(' + ')).join(' / ')})`+
        (step.temporary?' — intermediate merge':'')+(step.island_assumption?' — detached floor needs verification':'');
      steps.append(row);
    }
    const problems=[];
    if(report.unsegmented)problems.push('The robot has unsegmented traversable floor');
    const blocked=new Set(report.blockers.flatMap(block=>block.areas));
    if(blocked.size)problems.push(`Unresolved Spaces: ${[...blocked].join(', ')}`);
    if(report.limited)problems.push('The simulation reached its search limit');
    this.q('native-blockers').textContent=problems.join('. ')+(problems.length?'.':'');
  }
  _canReviewWitness(){
    return this._robotReady()&&!this.dirty&&!this._data?.stale&&this._data?.revision>0&&
      !this.assigning&&!this.review&&!this.pending&&!this._data?.native_witness_divide&&!this._witnessReceipt&&
      Boolean(this._chosen());
  }
  _witnessRequest(action,fields){
    return this._hass.callWS({type:'vacuum_manager/room_layout/native_witness_divide',action,build_id:ROOM_BUILD,
      revision:this._data.revision,signature:this._data.signature,footprint:this._source.identity,...fields});
  }
  _markWitness(){
    if(!this._canReviewWitness()||this.mode)return;
    this._witnessPreview=null;
    this.mode='mark_witness';
    this._setStatus(`Click inside the detached floor piece that should belong to ${this._zoneCaption(this._chosen())}.`);
    this._render();
  }
  async _previewWitness(p){
    if(this.mode!=='mark_witness'||!this._canReviewWitness())return;
    const zone=this.selected,point=[p.x,p.y];
    this.mode=null;
    this._setStatus('Reading the active robot map and checking the saved draft. No Divide is being sent.');
    await this._perform(async()=>{
      const review=await this._witnessRequest('preview',{zone,point});
      return ()=>{
        this._witnessPreview={review,zone,point};
        this._setStatus('Review the yellow floor piece and the blue cut. Nothing was sent.');
      };
    });
  }
  async _sendWitness(){
    const candidate=this._witnessPreview;
    if(!candidate||candidate.zone!==this.selected||!this._canReviewWitness()||this.mode)return;
    const {review,zone,point}=candidate;
    const ends=review.endpoints_mm.map(p=>`(${p.join(', ')})`).join(' to ');
    if(!window.confirm(`Change the Roborock map with ONE Divide?\n\n`+
      `Draft ${review.draft_revision}: N${review.segment} → ${review.room_names.join(' / ')}\n`+
      `Endpoints: ${ends} mm\nYellow piece must belong to ${review.marked_owner}.\n\n`+
      'The robot must be docked. No retry, merge, or later step will run.'))return;
    this._witnessPreview=null;
    const running=this._witnessReceipt={state:'running'};
    await this._perform(async()=>{
      const result=await this._witnessRequest('send',{zone,point,stamp:review.stamp,confirmation:'SEND FIRST DIVIDE ONLY'});
      return ()=>{
        this._witnessReceipt=result.send_attempts===0?null:result;
        if(result.send_attempts!==0)this._needsRefresh=true;
        this._setStatus(result.send_attempts===0?'The LAN guard stopped before dispatch. Review again.':
          'The single Divide attempt ended. Review its receipt below. No later step ran.',result.send_attempts===0);
      };
    });
    if(this._witnessReceipt===running){this._witnessReceipt={state:'no_result'};this._render();}
  }
  _renderWitness(){
    const candidate=this._witnessPreview;
    const show=this._canReviewWitness()&&!this.mode;
    const review=show&&candidate?.zone===this.selected?candidate.review:null;
    const result=this._witnessReceipt||this._data?.native_witness_divide;
    this.q('witness-panel').hidden=!this._hass?.user?.is_admin||!(result||this._data?.revision>0);
    this.q('witness-mark').disabled=!show;
    this.q('witness-send').disabled=!review;
    this.q('witness-send').hidden=!review;
    let text=review?`Draft ${review.draft_revision}, map flag ${review.map_flag}, V1 index ${review.map_index}: `+
      `N${review.segment} → ${review.room_names.join(' / ')}. Endpoints ${review.endpoints_mm.map(p=>`(${p.join(', ')})`).join(' → ')} mm. `+
      `The saved ${review.marked_owner} outline covers the entire yellow piece. `+
      `${review.grid_only?'Cell-centre model; not an exact outline match. ':''}`+
      `${review.detached_pieces} detached piece(s) modeled; firmware ownership is not yet verified.`:
      'In the saved draft, select the room that should own the piece. Mark the piece and review the exact first cut before sending.';
    if(result?.state==='running')text='Checking the docked robot, sending at most one Divide, and reading back the native map.';
    else if(result?.state==='pending'||result?.state==='no_result')text='No completed first-Divide receipt. Reload to inspect any saved attempt and read Native Map Diagnostics. Do not resend an uncertain attempt.';
    else if(result?.state==='complete'){
      const read=result.readback||{},piece=read.marked_piece;
      const states={verified:'First Divide verified on the native floor grid', split_observed:'Split observed, but not fully verified',
        unchanged:'Fresh native map still unchanged', unexpected:'Unexpected native partition', map_changed:'Map identity changed',
        footprint_changed:'Footprint changed', unavailable:'Fresh read-back not available'};
      const pieceStates={verified:`whole marked piece belongs to ${piece?.expected_room} (N${piece?.segment})`,
        wrong_output:`whole marked piece is on N${piece?.segment}, not the ${piece?.expected_room} output`,
        split_or_unassigned:'marked piece did not stay whole', missing_or_unassigned:'marked piece is missing or partly unassigned',
        ambiguous_output:'the whole piece was found, but the room mapping is ambiguous',
        tentative_output:`the whole piece is on N${piece?.segment}; room ownership is tentative because the boundary differs`};
      text=`N${result.segment}: ${result.send_attempts} LAN send attempt; RPC ${result.status}${result.retry_ack_seen?' (retry acknowledgment seen, not resent)':''}. `+
        `${states[read.state]||'Read-back not verified'}. `+
        (read.output_rooms?.length?`${read.room_mapping==='grid_equivalent'?'Read-back':'Tentative'} IDs: ${read.output_rooms.map(r=>`${r.name} N${r.segment}`).join(', ')}. `:'')+
        (piece?`Piece check: ${pieceStates[piece.state]}. `:'Marked-piece ownership not verified. ')+
        'No Merge or later Divide was sent. Published layout and historical receipt were not changed.';
    }
    this.q('witness-status').textContent=text;
  }
  _render(){this._renderNativeDiagnostics();this._renderRobot();this._renderAssignments();this._renderNative();this._renderWitness();}
}

if(!customElements.get('vacuum-manager-room-editor'))customElements.define('vacuum-manager-room-editor',VacuumManagerRoomEditor);

})();
