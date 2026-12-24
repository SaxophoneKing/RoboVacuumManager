// Vacuum Manager Room Editor 0.2.0 / build a60728d819e7e9e5bae9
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


const ROOM_BUILD = 'a60728d819e7e9e5bae9';
const COLORS = ['#0072b2','#e69f00','#009e73','#cc79a7','#d55e00','#56b4e9','#7e67bc','#5c8b33'];
const svg = name => document.createElementNS('http://www.w3.org/2000/svg', name);
const uid = type => `${type}-${Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2,'0')).join('')}`;
const tuple = p => `${p.x},${p.y}`;
const option = (value,label) => new Option(label,value);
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
        .row select,.inspector select{max-width:100%}
        #status[data-error=true]{color:var(--error-color)}
        .muted{color:var(--secondary-text-color)}
        dialog{max-width:min(440px,85vw);background:var(--card-background-color);color:var(--primary-text-color);border:1px solid var(--divider-color);border-radius:12px;padding:20px}
        dialog::backdrop{background:#0007}dialog label{display:grid;gap:4px;margin:10px 0}
        #review,#change{padding:10px;border:1px solid var(--primary-color);border-radius:7px;margin:10px 0}
        [hidden]{display:none!important}
      </style>
      <main>
        <header><a href="/config/integrations">← Devices &amp; services</a><h1>Vacuum Manager · Room Editor</h1></header>
        <p class="muted">Define rooms on the existing map. This editor does not start cleaning or change the robot’s map.</p>
        <p id="status" role="status" aria-live="polite">Loading the configured map…</p>
        <div class="tools">
          <button id="trace">Trace outline</button><button id="divide">Divide</button><button id="merge">Merge</button>
          <button id="finish" hidden>Finish outline</button><button id="vertex" hidden>Undo point</button>
          <button id="cancel" hidden>Cancel tool</button><button id="undo">Undo edit</button><button id="reload">Reload saved layout</button>
        </div>
        <svg id="map" aria-label="Map showing room shapes" viewBox="0 0 1 1"><image preserveAspectRatio="none"/><g id="regions"/><g id="sketch" pointer-events="none"/></svg>
        <section id="change" aria-labelledby="changetitle" hidden>
          <form id="changeform">
            <h2 id="changetitle"></h2><p id="changetext"></p>
            <label id="decisionlabel">Assignment<select id="decision"></select></label>
            <footer><button type="submit" class="primary">Apply to draft</button><button id="closechange" type="button">Cancel</button></footer>
          </form>
        </section>
        <div class="inspector" id="inspector" hidden></div>
        <h2>Area assignments</h2>
        <div id="list"></div>
        <div id="review" hidden></div>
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
      </main>`;
    this.regions=[]; this.newRooms=[]; this.undo=[]; this.points=[];this._mounted=false;
    this._bind(); this._render();
  }
  q(id){return this.shadowRoot.getElementById(id);}
  connectedCallback(){this._mounted=true;this._maybeLoad();}
  disconnectedCallback(){
    this._mounted=false;this._generation=(this._generation||0)+1;this._loading=false;this._started=false;
    if(this._imageUrl)URL.revokeObjectURL(this._imageUrl);
    this._imageUrl=null;this._data=null;this._size=null;
  }
  set hass(value){this._hass=value;this._maybeLoad();}
  _maybeLoad(){if(this._mounted && this._hass && !this._started && !this._loading){this._started=true;void this._load();}}
  _setStatus(text,error=false){const n=this.q('status');n.textContent=text;n.dataset.error=String(error);}
  _bind(){
    this.q('trace').onclick=()=>this._startTrace();
    this.q('divide').onclick=()=>this._start('divide');
    this.q('merge').onclick=()=>this._start('merge');
    this.q('finish').onclick=()=>this._finishTrace();
    this.q('vertex').onclick=()=>{this.points.pop();this._render();};
    this.q('cancel').onclick=()=>this._cancel();
    this.q('undo').onclick=()=>this._undo();
    this.q('reload').onclick=()=>{if(!this._loading&&!this._saving&&(!this.dirty||window.confirm('Discard this draft and reload the saved layout?')))void this._load();};
    this.q('map').onclick=e=>this._mapClick(e);
    this.q('closeroom').onclick=()=>this.q('newroom').close();
    this.q('closechange').onclick=()=>{this.pending=null;this._render();};
    this.q('newform').onsubmit=e=>{e.preventDefault();this._addArea();};
    this.q('changeform').onsubmit=e=>{e.preventDefault();this._applyChange();};
    this.q('preview').onclick=()=>{this.review=true;this._render();};
    this.q('save').onclick=()=>void this._save();
  }
  async _load(){
    if(!this._hass?.user?.is_admin){this._setStatus('A Home Assistant administrator account is required.',true);return;}
    this._loading=true;this._size=null;this._setStatus('Loading the configured map…');this._render();
    const gen=this._generation=(this._generation||0)+1;
    let url;
    try{
      const data=await this._hass.callWS({type:'vacuum_manager/room_layout/get'});
      if(data.build_id!==ROOM_BUILD)throw new Error('Room editor and backend builds do not match. Reload Home Assistant.');
      const path=this._hass.states?.[data.map_entity]?.attributes?.entity_picture;
      if(typeof path!=='string'||!path.startsWith('/api/image_proxy/'))throw new Error('No map image is available. Check the configured Roborock map.');
      const src=new URL(path,window.location.origin);
      if(src.origin!==window.location.origin)throw new Error('Only the local Home Assistant map is supported.');
      const response=await fetch(src,{cache:'no-store',redirect:'error'});
      if(!response.ok)throw new Error('Home Assistant could not serve the map image.');
      const blob=await response.blob();
      if(!['image/png','image/jpeg','image/webp'].includes(blob.type)||blob.size>20*1024*1024)throw new Error('The map must be a PNG, JPEG or WebP image under 20 MB.');
      url=URL.createObjectURL(blob);
      const probe=new Image();probe.src=url;await probe.decode();
      if(gen!==this._generation)return;
      const size=[probe.naturalWidth,probe.naturalHeight];
      if(!size.every(n=>n>0&&n<=20000))throw new Error('The map image dimensions are not supported.');
      if(this._imageUrl)URL.revokeObjectURL(this._imageUrl);
      this._imageUrl=url;url=null;this._size=size;
      const image=this.q('map').querySelector('image');
      image.setAttribute('width',size[0]);image.setAttribute('height',size[1]);image.setAttribute('href',this._imageUrl);
      this.q('map').setAttribute('viewBox',`0 0 ${size.join(' ')}`);
      this._readLayout(data);
    }catch(err){if(gen===this._generation)this._setStatus(err.message||'Unable to open the room editor.',true);}
    finally{if(url)URL.revokeObjectURL(url);if(gen===this._generation){this._loading=false;this._render();}}
  }
  _readLayout(data){
    this._data=data;
    this.stale=Boolean(data.layout&&(data.layout.signature!==data.signature||!matchesSize(data.layout.size,this._size)));
    this.regions=structuredClone(this.stale?[]:data.layout?.regions||[]);
    this.newRooms=[];this.undo=[];this.mode=null;this.points=[];this.pending=null;
    this.selected=this.regions[0]?.id;this.review=false;this.dirty=false;this.replaceLayout=false;
    this._setStatus(this.stale?'The saved layout is for a different map or calibration. Trace a replacement outline to continue.':
      this.regions.length?`Loaded layout revision ${data.layout.revision}. Select a space to divide, merge or assign it.`:
        'Trace the outer boundary of the space you want to divide. No room outlines are imported in this preview.');
  }
  _snapshot(){
    this.undo.push(structuredClone({regions:this.regions,newRooms:this.newRooms,selected:this.selected,
      dirty:this.dirty,stale:this.stale,replaceLayout:this.replaceLayout}));
    if(this.undo.length>30)this.undo.shift();
    this.dirty=true;this.review=false;
  }
  _undo(){const prior=this.undo.pop();if(!prior)return;Object.assign(this,prior);this._cancel();}
  _cancel(){this.mode=null;this.points=[];this.pending=null;this.review=false;this._setStatus('Select a space or choose an editing tool.');this._render();}
  _chosen(){return this.regions.find(r=>r.id===this.selected);}
  _startTrace(){
    if(!this._size||(this.regions.length||this.stale)&&!window.confirm('Start a replacement layout? The saved layout stays until you publish.'))return;
    this._start('trace');
  }
  _start(mode){
    if(!this._size||this._loading||this._saving||mode!=='trace'&&!this._chosen())return;
    this.mode=mode;this.points=[];this.review=false;
    this._setStatus({trace:'Click the corners of the starting space in order. Then choose Finish outline.',
      divide:'Click near the selected boundary to start, add optional bends inside, then click near the boundary to finish.',
      merge:'Click a neighboring space to merge with the highlighted one.'}[mode]);this._render();
  }
  _finishTrace(){
    try{
      const points=roomOutline(this.points);
      this._snapshot(); const id=uid('region');
      this.replaceLayout=Boolean(this._data.layout);this.stale=false;
      this.regions=[{id,points,area_id:null}];this.newRooms=[];this.selected=id;
      this._cancel();this._setStatus('Outline added to the draft. Use Divide to cut it into rooms.');
    }catch(err){this._setStatus(err.message,true);}
  }
  _point(e){
    const m=this.q('map').getScreenCTM();if(!m)return null;
    const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(m.inverse());
    return p.x>=0&&p.y>=0&&p.x<=this._size[0]&&p.y<=this._size[1]?{x:p.x,y:p.y}:null;
  }
  _mapClick(e){
    if(!this._size||this._saving||this._loading||this.pending||this.review)return;
    const p=this._point(e);if(!p)return;
    const hit=e.target.dataset?.region;
    try{
      if(this.mode==='trace'){
        if(this.points.length>=160)throw new Error('The outline has reached the 160-point limit.');
        this.points.push(p);
      }else if(this.mode==='divide'){
        if(this.regions.length>=48)throw new Error('This layout already has 48 regions.');
        const region=this._chosen();
        const near=snapRoomBoundary(region.points,p,Math.max(3,Math.min(20,Math.min(...this._size)*.035)));
        if(!this.points.length){if(!near)throw new Error('Start closer to the selected boundary.');this.points=[near];}
        else if(near){
          const parts=divideRoom(region.points,[...this.points,near]);
          this._offer({kind:'divide',region,parts});
        }else if(this.points.length<40)this.points.push(p);
        else throw new Error('Finish near the boundary or undo a bend.');
      }else if(this.mode==='merge')this._merge(hit);
      else if(hit)this.selected=hit;
      this._render();
    }catch(err){this._setStatus(err.message,true);}
  }
  _merge(id){
    const primary=this._chosen(),other=this.regions.find(r=>r.id===id);
    if(!other||!primary||other===primary)return;
    this._offer({kind:'merge',region:primary,other,parts:[mergeRooms(primary.points,other.points)]});
  }
  _offer(change){
    this.pending=change;
    const divide=change.kind==='divide';
    this.q('changetitle').textContent=divide?'Review division':'Review merge';
    this.q('changetext').textContent=divide?'Check the two highlighted pieces and choose where to keep any existing assignment.':'Check the combined outline. This does not remove or rename any Home Assistant Area.';
    const choices=divide?[option('0','Keep the original Area on Piece 1'),option('1','Keep the original Area on Piece 2'),option('none','Leave both unassigned')]:
      [option('first',`Keep ${this._areaName(change.region.area_id)}`),option('second',`Keep ${this._areaName(change.other.area_id)}`),option('none','Leave unassigned')];
    this.q('decision').replaceChildren(...choices);
    this.q('decisionlabel').hidden=divide?!change.region.area_id:change.region.area_id===change.other.area_id;
    this._render();this.q('change').querySelector('button').focus();
  }
  _applyChange(){
    const c=this.pending;if(!c)return;
    const assignment=this.q('decision').value;
    this._snapshot();
    const index=this.regions.indexOf(c.region);
    if(c.kind==='divide'){
      const keep=assignment==='none'?-1:Number(assignment), otherId=uid('region');
      const pieces=c.parts.map((points,i)=>({id:i===(keep===1?0:1)?otherId:c.region.id,points,area_id:i===keep?c.region.area_id:null}));
      this.regions.splice(index,1,...pieces);this.selected=otherId;
    }else{
      const area_id=assignment==='first'?c.region.area_id:assignment==='second'?c.other.area_id:null;
      this.regions[index]={...c.region,points:c.parts[0],area_id};
      this.regions=this.regions.filter(r=>r!==c.other);this.selected=c.region.id;
    }
    this._cancel();
  }
  _areaChoices(){
    const floors=new Map((this._data?.floors||[]).map(f=>[f.id,f.name]));
    return [...(this._data?.areas||[]),...this.newRooms.map(r=>({...r,name:`${r.name} (new)`}))]
      .map(a=>({...a,label:a.floor_id&&floors.has(a.floor_id)?`${a.name} · ${floors.get(a.floor_id)}`:a.name}))
      .sort((a,b)=>a.label.localeCompare(b.label));
  }
  _areaName(id){return !id?'Unassigned':this._areaChoices().find(a=>a.id===id)?.label||'Missing Area';}
  _picker(region,label){
    const items=this._areaChoices();
    const select=document.createElement('select');select.setAttribute('aria-label',label);
    select.append(option('','Unassigned'),...items.map(a=>option(a.id,a.label)),option(':new','+ New Room'));
    if(region.area_id&&!items.some(a=>a.id===region.area_id))select.prepend(option(region.area_id,'Missing Area · reassign'));
    select.value=region.area_id||'';select.disabled=Boolean(this.mode||this.review||this._saving||this._loading);
    select.onchange=()=>{
      this.selected=region.id;
      if(select.value===':new'){
        this.q('name').value='';
        this.q('floor').replaceChildren(option('','No floor'),...(this._data.floors||[]).map(f=>option(f.id,f.name)));
        this._render();this.q('newroom').showModal();this.q('name').focus();return;
      }
      this._snapshot();region.area_id=select.value||null;this._render();
    };
    return select;
  }
  _addArea(){
    const region=this._chosen(),name=this.q('name').value.trim(),floor=this.q('floor').value||null;
    if(!region||!name)return;
    if([...this._data.areas,...this.newRooms].some(a=>a.name.toLowerCase()===name.toLowerCase())){
      this._setStatus('An Area with that name already exists. Choose it from the dropdown.',true);this.q('newroom').close();return;
    }
    this._snapshot();const id=uid('new');
    this.newRooms.push({id,name,floor_id:floor});region.area_id=id;
    this.q('newroom').close();this._render();
  }
  async _save(){
    if(!this.dirty||!this.review||this.mode||this._saving||!this._size||this.stale)return;
    const gen=this._generation;this._saving=true;this._render();
    try{
      const data=await this._hass.callWS({type:'vacuum_manager/room_layout/save',signature:this._data.signature,
        revision:this._data.layout?.revision||0,size:this._size,regions:this.regions,
        new_rooms:this.newRooms.filter(room=>this.regions.some(r=>r.area_id===room.id)),replace_layout:this.replaceLayout});
      if(gen!==this._generation)return;
      this._readLayout(data);this._setStatus(`Layout revision ${data.layout.revision} published. No commands were sent to the vacuum.`);
    }catch(err){if(gen===this._generation)this._setStatus(err.message||'The layout could not be saved.',true);}
    finally{this._saving=false;if(gen===this._generation)this._render();}
  }
  _draw(){
    const layer=this.q('regions'),sketch=this.q('sketch');layer.replaceChildren();sketch.replaceChildren();
    if(!this._size)return;
    const span=Math.min(...this._size),visible=this.pending?.parts||null;
    const regions=visible?visible.map((points,i)=>({points,id:`piece${i}`})):this.regions;
    for(const [i,r] of regions.entries()){
      const poly=svg('polygon');poly.setAttribute('points',r.points.map(tuple).join(' '));
      poly.dataset.region=r.id;
      poly.setAttribute('fill',COLORS[i%COLORS.length]);poly.setAttribute('fill-opacity',r.id===this.selected||visible?'.54':'.32');
      poly.setAttribute('stroke',r.id===this.selected?'#ffffff':COLORS[i%COLORS.length]);
      poly.setAttribute('stroke-width',r.id===this.selected?'3':'2');poly.setAttribute('vector-effect','non-scaling-stroke');
      layer.append(poly);
      {
        const text=svg('text'), center=roomLabelPoint(r.points);
        text.setAttribute('x',center.x);text.setAttribute('y',center.y);text.setAttribute('font-size',span*.045);text.setAttribute('fill','white');
        text.setAttribute('stroke','#202020');text.setAttribute('stroke-width',span*.006);text.setAttribute('paint-order','stroke');text.setAttribute('text-anchor','middle');text.setAttribute('pointer-events','none');
        text.textContent=visible?(visible.length===1?'Merged space':`Piece ${i+1}`):String(i+1);layer.append(text);}
    }
    if(this.points.length&&!visible){
      const line=svg('polyline');line.setAttribute('points',this.points.map(tuple).join(' '));line.setAttribute('fill','none');
      line.setAttribute('stroke','#fff');line.setAttribute('stroke-width','3');line.setAttribute('vector-effect','non-scaling-stroke');
      line.setAttribute('stroke-dasharray','5 3');sketch.append(line);
      for(const p of this.points){const dot=svg('circle');dot.setAttribute('cx',p.x);dot.setAttribute('cy',p.y);
        dot.setAttribute('r',span*.008);dot.setAttribute('fill','#fff');dot.setAttribute('stroke','#334155');sketch.append(dot);}
    }
  }
  _render(){
    const blocked=!this._size||this._loading||this._saving,editBlocked=blocked||Boolean(this.mode||this.review);
    const chosen=this._chosen();
    this.q('change').hidden=!this.pending;
    this.q('map').toggleAttribute('hidden',!this._size);this.q('map').dataset.drawing=String(this.mode==='trace'||this.mode==='divide');
    for(const id of ['trace','divide','merge']){
      this.q(id).disabled=editBlocked||(id!=='trace'&&(!chosen||id==='merge'&&this.regions.length<2));
      this.q(id).setAttribute('aria-pressed',String(this.mode===id));
    }
    this.q('finish').hidden=this.mode!=='trace';this.q('finish').disabled=this.points.length<3;
    this.q('vertex').hidden=!['trace','divide'].includes(this.mode);this.q('vertex').disabled=!this.points.length||Boolean(this.pending);
    this.q('cancel').hidden=!this.mode&&!this.review;this.q('undo').disabled=blocked||!this.undo.length;
    this.q('reload').disabled=this._loading||this._saving;
    this.q('preview').disabled=editBlocked||!this.dirty||this.stale;this.q('preview').hidden=Boolean(this.review);
    this.q('save').hidden=!this.review;this.q('save').disabled=blocked;
    const inspector=this.q('inspector'),list=this.q('list'),review=this.q('review');
    inspector.hidden=!chosen;inspector.replaceChildren();list.replaceChildren();
    if(chosen)inspector.append('Selected on map: ',this._picker(chosen,'Home Assistant Area for the selected map region'));
    for(const [i,r] of this.regions.entries()){
      const row=document.createElement('div');row.className='row';row.dataset.selected=String(chosen===r);
      const button=document.createElement('button'),swatch=document.createElement('span');button.type='button';
      swatch.className='swatch';swatch.style.background=COLORS[i%COLORS.length];swatch.setAttribute('aria-hidden','true');
      button.append(swatch,`Region ${i+1}`);button.setAttribute('aria-pressed',String(chosen===r));button.disabled=blocked||Boolean(this.pending||this.review||this.mode&&this.mode!=='merge');
      button.onclick=()=>{try{if(this.mode==='merge')this._merge(r.id);else{this.selected=r.id;this._render();}}catch(err){this._setStatus(err.message,true);}};
      row.append(button,this._picker(r,`Area for region ${i+1}`));list.append(row);
    }
    if(!this.regions.length)list.textContent='No regions yet.';
    review.hidden=!this.review;
    const count=this.newRooms.filter(n=>this.regions.some(r=>r.area_id===n.id)).length;
    review.textContent=`Review ${this.regions.length} region(s), including ${this.regions.filter(r=>!r.area_id).length} unassigned. Publishing will create ${count} new HA Area(s). No cleanup footprint or robot action is generated.${this.replaceLayout?' This replaces the saved layout.':''}`;
    this._draw();
  }
}

if(!customElements.get('vacuum-manager-room-editor'))customElements.define('vacuum-manager-room-editor',VacuumManagerRoomEditor);

})();
