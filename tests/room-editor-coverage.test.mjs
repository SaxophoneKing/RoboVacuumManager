import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {test} from 'node:test';

class FakeElement {
  constructor(tag){this.tag=tag;this.children=[];this.attributes={};this.dataset={};this.style={};}
  setAttribute(key,value){this.attributes[key]=String(value);}
  removeAttribute(key){delete this.attributes[key];}
  append(...args){this.children.push(...args);}
  replaceChildren(...args){this.children=args;if(this.tag==='select')this.value=args[0]?.value||'';}
  get options(){return this.children;}
  focus(){}
}
function editor(confirm=()=>true,timers={setTimeout,clearTimeout}){
  let element;
  const assets=readFileSync(new URL('../custom_components/vacuum_manager/www/vacuum-manager-rooms.js',import.meta.url),'utf8');
  runInNewContext(assets,{
    ...timers,
    HTMLElement:class {},
    customElements:{get:()=>null,define:(name,cls)=>{element=cls;}},
    document:{createElement:tag=>new FakeElement(tag),createElementNS:(_,tag)=>new FakeElement(tag)},
    Option:class {constructor(label,value){Object.assign(this,{label,value});}},
    atob,Blob,crypto:globalThis.crypto,window:{confirm},URL:{createObjectURL:()=> 'blob:fixture',revokeObjectURL:()=>{}},
    Image:class {naturalWidth=12;naturalHeight=10;async decode(){}},
  });
  const e=Object.create(element.prototype);
  e.testBuild=assets.match(/^\/\/ .+ build (\w+)/)[1];
  e.assets=assets;
  return e;
}

const outline=[[[{x:0,y:0},{x:6,y:0},{x:6,y:6},{x:0,y:6}]]];
const clipped=[[[{x:0,y:0},{x:4,y:0},{x:4,y:6},{x:0,y:6}]]];

function draftEditor(confirm,timers) {
  const e=editor(confirm,timers),nodes=new Map(),calls=[];
  Object.assign(e,{_data:{signature:'frame',revision:0},_size:[12,10],
    _source:{identity:'footprint',outline,unresolved:0},regions:[],newRooms:[],points:[],undo:[],dirty:false});
  e.q=id=>{
    if(!nodes.has(id))nodes.set(id,Object.assign(new FakeElement(id),{
      toggleAttribute(key,on){this[key]=on;},focus(){},showModal(){this.open=true;},close(){this.open=false;this.onclose?.();},
      setCustomValidity(value){this.customValidity=value;},reportValidity(){},querySelector(){return this.image??=new FakeElement('image');},
    }));
    return nodes.get(id);
  };
  const seed=[{id:'robot-1',area_id:null,polygons:outline},{id:'robot-2',area_id:null,polygons:clipped}];
  const a={id:'robot-1',area_id:null,polygons:clipped},b={id:'zone-3',area_id:null,polygons:outline};
  const choices=[{id:'drawn',lines:[[{x:2,y:0},{x:4,y:6}]],changes:[a,b]},
    {id:'robot',lines:[[{x:2,y:0},{x:2,y:6}]],changes:[{...a,polygons:outline},b]}];
  const areas=[{id:'kitchen',name:'Kitchen',floor_id:'lower'},{id:'hall',name:'Hall',floor_id:null}];
  const floors=[{id:'lower',name:'Ground'}];
  let saved=null, published=false, revision=0;
  e._hass={user:{is_admin:true},callWS:async msg=>{
    calls.push(msg);
    if(msg.action==='get')return {build_id:e.testBuild,signature:'frame',revision,published_revision:published?8:7,published,regions:saved?.regions||[],new_rooms:saved?.new_rooms||[],
      source:{image:'QQ==',size:[12,10],identity:'footprint',unresolved:0,surface_id:'scan',outline}};
    if(msg.action==='start')return {regions:seed};
    if(msg.action==='divide')return {choices};
    if(msg.action==='assign_detached')return {segment:6,piece:clipped,choices:[{id:'detached',lines:[],
      changes:[{...seed[0],polygons:clipped},{...seed[1],polygons:outline}]}]};
    if(msg.action==='merge')return {choices:[{id:'merge',lines:[],changes:[seed[0]]}]};
    if(msg.action==='areas')return {areas,floors};
    if(msg.action==='save'){saved={regions:msg.regions,new_rooms:msg.new_rooms};return {revision:++revision,...saved};}
    if(msg.action==='publish'){published=true;return {regions:saved.regions,areas,floors,published_revision:8};}
    throw new Error(`unexpected action: ${msg.action}`);
  }};
  e._point=event=>event.point;
  return {e,calls,seed,choices};
}

test('robot draft is separate, preview requires explicit choice, undo restores and save reopens geometry only',async()=>{
  const {e,calls,seed,choices}=draftEditor();
  await e._loadRobot();
  assert.doesNotMatch(e.assets,/Trace room|Open published layout tools|Review native sync/);
  assert.equal(e.q('assignments').hidden,true);
  assert.equal(e.q('robot-save').disabled,true);
  await e._startRobotDraft();
  assert.equal(e.regions,seed);
  assert.equal(e.q('robot-save').disabled,false);
  e._bindRobot();
  e._robotTool('divide');
  e._robotMapClick({point:{x:3,y:0}});
  assert.equal(e.points.length,1);
  e._robotMapClick({point:{x:3,y:6}});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(calls.at(-1).first,'robot-1');
  assert.equal(calls.at(-1).new_id,'zone-3');
  assert.equal('surface_id' in calls.at(-1),false);
  assert.doesNotMatch(e.assets,/Carpet transition|Surface transition line/);
  assert.equal(JSON.stringify(calls.at(-1).points),'[[3,0],[3,6]]');
  assert.equal(e.regions,seed);
  assert.equal(e.pending.choice,0);
  assert.equal(e.q('robot-save').disabled,true);
  const buttons=e.q('robot-picks').children;
  assert.deepEqual(buttons.map(b=>b.textContent),['Drawn line','Original robot divider']);
  buttons[1].onclick();
  assert.equal(e.regions,seed);
  e.q('robot-apply').onclick();
  assert.equal(e.regions[0],choices[1].changes[0]);
  assert.equal(e.regions[1],seed[1]);
  assert.equal(e.regions[2].id,'zone-3');
  e.q('robot-undo').onclick();
  assert.equal(e.regions,seed);
  await e._saveRobot();
  await e._loadRobot();
  assert.equal(e.regions,seed);
  assert.equal(e.dirty,false);
  assert.equal(e._data.revision,1);
  assert.ok(calls.every(c=>c.type.endsWith('/robot_draft')&&!('sync_native' in c)));
  assert.equal(calls.find(c=>c.action==='save').new_rooms.length,0);
});

test('detached transfer highlights a whole piece, requires Apply, keeps Areas, supports undo and saves only locally',async()=>{
  const {e,calls}=draftEditor();
  e._bindRobot();await e._loadRobot();await e._startRobotDraft();await e._showAssignments();
  e._assignArea('robot-2','hall');e._assignArea('robot-1','kitchen');e.q('edit-divisions').onclick();
  const old=e.regions;
  assert.match(e.q('robot-zones').children[0].textContent,/Kitchen/);
  e.q('robot-assign_detached').onclick();
  assert.match(e.q('status').textContent,/Kitchen/);
  e.q('map').onclick({point:{x:2,y:1}});
  await new Promise(resolve=>setImmediate(resolve));
  const request=calls.at(-1);
  assert.equal(request.action,'assign_detached');
  assert.equal(request.first,'robot-1');
  assert.equal(JSON.stringify(request.point),'[2,1]');
  assert.ok(request.regions.every(r=>r.area_id===null));
  assert.equal(e.regions,old);
  assert.match(e.q('robot-review-detail').textContent,/N6.*Kitchen.*does not edit the vacuum/);
  assert.equal(e.q('sketch').children.at(-1).attributes.fill,'#ffdf4d');
  assert.equal(e.q('robot-save').disabled,true);
  e.q('robot-cancel').onclick();assert.equal(e.regions,old);
  await e._proposeRobot('assign_detached',{point:[2,1]});e.q('robot-apply').onclick();
  assert.equal(e.regions[0].area_id,'kitchen');assert.equal(e.regions[1].area_id,'hall');
  assert.equal(e.regions[0].polygons,clipped);
  e.q('robot-undo').onclick();assert.equal(e.regions,old);
  await e._proposeRobot('assign_detached',{point:[2,1]});e.q('robot-apply').onclick();
  await e._saveRobot();await e._loadRobot();
  assert.equal(e.regions[0].area_id,'kitchen');assert.equal(e.regions[0].polygons,clipped);
  assert.equal(e.regions[1].area_id,'hall');
  assert.ok(calls.every(c=>!['publish','native_divide_test'].includes(c.action)));
});

test('merge does not apply on selection and cancellation leaves both zones unchanged',async()=>{
  const {e,calls,seed}=draftEditor();
  await e._loadRobot();await e._startRobotDraft();
  e._robotTool('merge');e.q('robot-zones').children[1].onclick();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(calls.at(-1).action,'merge');
  assert.equal(calls.at(-1).other,'robot-2');
  assert.equal(e.regions,seed);
  assert.equal(e.q('robot-cancel').textContent,'Keep current zones');
  e._cancelRobot();
  assert.equal(e.regions,seed);
  assert.equal(e.pending,null);
});

test('map refresh does not transplant dirty draft geometry onto a changed footprint',async()=>{
  const {e,seed}=draftEditor();
  await e._loadRobot();await e._startRobotDraft();
  e._hass.callWS=async()=>({build_id:e.testBuild,signature:'frame',revision:0,regions:[],
    source:{image:'QQ==',size:[12,10],identity:'changed',unresolved:0,outline}});
  await e._loadRobot(true);
  assert.equal(e.regions,seed);
  assert.equal(e._source.identity,'footprint');
  assert.equal(e.q('robot-save').disabled,true);
  assert.match(e.q('status').textContent,/Draft kept in this tab/);
});

test('area assignment follows geometry; publishing sends saved revision only',async()=>{
  const {e,calls}=draftEditor();
  e._bindRobot();await e._loadRobot();await e._startRobotDraft();
  assert.equal(calls.some(c=>c.action==='areas'),false);
  await e._showAssignments();
  assert.equal(e.q('assignments').hidden,false);
  assert.equal(e.q('robot-divide').disabled,true);
  assert.equal(e.q('review-layout').disabled,true);
  const first=e.q('assign-list').children[0].children[1];
  first.value='kitchen';first.onchange();
  e._assignArea('robot-2','hall');
  assert.equal(e.q('review-layout').disabled,true);
  await e._saveRobot();
  assert.equal(e.q('review-layout').disabled,false);
  assert.equal(calls.at(-1).regions[1].area_id,'hall');
  e.q('review-layout').onclick();
  assert.equal(e.q('publish-layout').disabled,false);
  await e._publishRobot();
  assert.equal(calls.at(-1).action,'publish');
  assert.equal(calls.at(-1).published_revision,7);
  assert.equal(calls.at(-1).revision,1);
  assert.equal('regions' in calls.at(-1),false);
  assert.equal(e.q('review-layout').hidden,true);
  await e._loadRobot();await e._showAssignments();
  assert.equal(e.regions[0].area_id,'kitchen');
  assert.equal(e.q('review-layout').hidden,true);
});

test('new Area is a plan only; changing a boundary clears only affected assignments and Undo restores them',async()=>{
  const {e,calls}=draftEditor();
  e._bindRobot();await e._loadRobot();await e._startRobotDraft();await e._showAssignments();
  e._assignArea('robot-2','hall');
  e._showNewArea('robot-1');
  e.q('name').value='Nursery';e.q('floor').value='lower';e._addNewArea();
  const planned=e.newRooms[0];
  assert.equal(planned.name,'Nursery');
  assert.equal(planned.floor_id,'lower');
  assert.equal(calls.at(-1).action,'areas');
  e.q('edit-divisions').onclick();
  e.selected='robot-1';
  await e._proposeRobot('divide',{points:[[2,0],[4,6]],new_id:'zone-3'});
  assert.ok(calls.at(-1).regions.every(r=>r.area_id===null));
  e._applyRobot();
  assert.equal(e.regions[0].area_id,null);
  assert.equal(e.regions[1].area_id,'hall');
  assert.equal(e.newRooms.length,0);
  e.q('robot-undo').onclick();
  assert.equal(e.regions[0].area_id,planned.id);
  assert.equal(e.newRooms[0],planned);
  await e._saveRobot();await e._loadRobot();
  assert.equal(e.newRooms[0],planned);
  assert.equal(calls.some(c=>c.action==='publish'),false);
  await e._startRobotDraft();assert.equal(e.newRooms.length,0);
  assert.ok(e.regions.every(r=>r.area_id===null));
});

test('display numbering ignores sparse internal IDs, includes unlabeled floor, and survives merge, undo and reload',async()=>{
  const {e,seed}=draftEditor();
  e._bindRobot();await e._loadRobot();
  seed[0].id='robot-21';seed[1].id='zone-10';
  seed.push({id:'robot-unlabeled',area_id:null,polygons:outline});
  await e._startRobotDraft();
  const titles=()=>e.q('robot-zones').children.map(b=>b.textContent);
  assert.deepEqual(titles(),['Zone 1','Zone 2','Zone 3 (unlabeled at import)']);
  await e._proposeRobot('merge',{other:'zone-10'});e._applyRobot();
  assert.deepEqual(titles(),['Zone 1','Zone 2 (unlabeled at import)']);
  assert.deepEqual(Array.from(e.regions,r=>r.id),['robot-21','robot-unlabeled']);
  e.q('robot-undo').onclick();
  assert.deepEqual(titles(),['Zone 1','Zone 2','Zone 3 (unlabeled at import)']);
  await e._saveRobot();await e._loadRobot();await e._showAssignments();
  assert.deepEqual(e.q('assign-list').children.map(row=>row.children[0].textContent),titles());
  assert.deepEqual(e.q('regions').children.filter(el=>el.tag==='text').map(el=>el.textContent),['1','2','3']);
  assert.deepEqual(Array.from(e.regions,r=>r.id),['robot-21','zone-10','robot-unlabeled']);
});

test('native check sends a read-only request pinned to the published revision, not the working draft',async()=>{
  const {e,calls}=draftEditor();
  await e._loadRobot();await e._startRobotDraft();
  const original=e._hass.callWS, working=e.regions;
  e._hass.callWS=async msg=>{
    if(msg.action!=='native_preflight')return original(msg);
    calls.push(msg);
    return {revision:7,robot_count:2,target_count:1,status:'planned',one_edit_candidate:true,
      area_matches:[{area_name:'Kitchen',segments:[1,2],current_name:null}],
      steps:[{kind:'merge',inputs:['1','2'],outputs:['P1'],groups:[['Kitchen']]}],blockers:[],
      first_edit:{segments:[],candidate:{kind:'merge',segments:[1,2],groups:[['Kitchen']],completed:['Kitchen'],lines:[]}}};
  };
  await e._checkNative();
  assert.equal(calls.at(-1).action,'native_preflight');
  assert.equal(calls.at(-1).published_revision,7);
  assert.equal('regions' in calls.at(-1),false);
  assert.equal(e.regions,working);
  assert.equal(e.dirty,true);
  assert.match(e.q('native-summary').textContent,/independently of the full simulation/);
  assert.match(e.q('native-first').textContent,/Would complete: Kitchen/);
  assert.match(e.q('native-areas').children[0].textContent,/not a one-room naming match/);
  assert.match(e.q('native-steps').children[0].textContent,/Merge 1 \+ 2/);
  await e._loadRobot();
  assert.equal(e.q('native-report').hidden,true);
});

test('first-edit report explains protected segments and rejected cuts without issuing a command on map preview',async()=>{
  const {e,calls}=draftEditor();
  e._bindRobot();await e._loadRobot();await e._startRobotDraft();
  e._data.published=true;e.dirty=false; // The loaded map is the unchanged published draft.
  const original=e._hass.callWS;
  e._hass.callWS=async msg=>{
    if(msg.action!=='native_preflight')return original(msg);
    calls.push(msg);
    return {revision:7,robot_count:3,target_count:5,status:'blocked',area_matches:[],steps:[],blockers:[],
      first_edit:{candidate:{kind:'split',segments:[4],completed:['Hall'],groups:[['Hall'],['Entry']],
        lines:[[{x:2,y:0},{x:2,y:6}]]},segments:[
        {segment:1,protected:true,components:1,overlaps:[{name:'Bedroom',segment_percent:100,space_percent:100}],checks:[]},
        {segment:5,protected:false,components:1,overlaps:[{name:'Kitchen',segment_percent:75,space_percent:80}],
          checks:[{reason:'grid_changed',count:2,cell:{row:2,column:3}}]},
      ]}};
  };
  await e._checkNative();
  assert.match(e.q('native-first').textContent,/Divide robot segment\(s\) 4/);
  assert.match(e.q('native-first').textContent,/firmware acceptance is unverified/);
  const rows=e.q('native-segments').children;
  assert.match(rows[0].children[0].children[0].textContent,/Segment 1 — protected exact match/);
  assert.match(rows[1].children[0].children[1].children[0].textContent,/75% of this floor, 80% of the published Space/);
  assert.match(rows[1].children[0].children[1].children[1].textContent,/grid row 2, column 3.*2 occurrences/);
  const before=calls.length;
  e.q('native-show-line').onclick();
  assert.ok(e.q('sketch').children.some(el=>el.attributes.stroke==='#ffcc40'));
  assert.equal(calls.length,before);
  e.dirty=true;e._render();
  assert.equal(e.q('native-show-line').hidden,true);
  assert.equal(e.q('sketch').children.some(el=>el.attributes.stroke==='#ffcc40'),false);
});

test('detached-floor preview distinguishes projected ownership from unresolved floor',()=>{
  const {e}=draftEditor();
  const candidate={kind:'split',segments:[3],completed:['Dining','Kitchen'],groups:[['Dining'],['Kitchen']],
    lines:[],detached_kept:8,detached_unresolved:0,checked_percent:96.5};
  const report={status:'blocked',first_edit:{segments:[],candidate}};
  e._renderFirstEdit(report);
  const text=()=>e.q('native-first').textContent;
  assert.match(text(),/Projected exact Spaces: Dining, Kitchen/);
  assert.match(text(),/96.5% of the segment/);
  assert.match(text(),/8 detached piece\(s\) kept whole/);
  assert.match(text(),/would need robot-map read-back/);
  Object.assign(candidate,{completed:[],detached_kept:7,detached_unresolved:1});
  e._renderFirstEdit(report);
  assert.match(text(),/1 detached piece\(s\) have unresolved native ownership/);
  assert.match(text(),/no exact whole-Space match is claimed/);
  assert.doesNotMatch(text(),/Projected exact Spaces|Would complete/);
});

test('rejected finite stroke can be inspected without writes or a valid candidate',()=>{
  const {e,calls}=draftEditor();
  e._data.published=true;e._data.published_revision=7;
  const trial={endpoints:[{x:1,y:2},{x:4,y:2}],crossings:[[{x:2,y:2},{x:3,y:2}]],
    span_count:1,piece_count:1,stage:'published',reason:'finite_piece_count'};
  e._nativeReport={status:'blocked',first_edit:{candidate:null,segments:[{
    segment:3,components:9,protected:false,overlaps:[],checks:[],attempts:[trial],
  }]}};
  e._renderFirstEdit(e._nativeReport);
  const button=e.q('native-segments').children[0].children[0].children[1].children[0].children[1];
  assert.equal(button.disabled,false);
  button.onclick();
  const drawn=e.q('sketch').children;
  assert.equal(drawn.filter(el=>el.tag==='circle').length,2);
  assert.ok(drawn.some(el=>el.attributes.stroke==='#ffcc40'));
  assert.match(e.q('native-overlay-notice').textContent,/1 piece\(s\) from the checked component/);
  assert.match(e.q('native-overlay-notice').textContent,/did not separate the connected floor/);
  assert.equal(calls.length,0);
  e.dirty=true;e._drawRobot();
  assert.equal(e.q('native-overlay-notice').hidden,true);
});

test('engine error still draws endpoints and labels unavailable counts without implying a cut',()=>{
  const {e,calls}=draftEditor();
  e._data.published=true;e._data.published_revision=7;
  const trial={endpoints:[{x:1,y:2},{x:4,y:2}],crossings:[],span_count:null,
    piece_count:null,published_piece_count:2,stage:'rounded',reason:'geometry_check_failed',error_step:'rounded_split'};
  e._nativeReport={status:'blocked',first_edit:{candidate:null,segments:[{
    segment:3,components:9,protected:false,overlaps:[],checks:[],attempts:[trial],
  }]}};
  e._renderFirstEdit(e._nativeReport);
  const button=e.q('native-segments').children[0].children[0].children[1].children[0].children[1];
  button.onclick();
  assert.equal(e.q('sketch').children.filter(el=>el.tag==='circle').length,2);
  assert.equal(e.q('sketch').children.some(el=>el.attributes.stroke==='#ffcc40'),false);
  assert.match(e.q('native-overlay-notice').textContent,/piece count unavailable \(published stroke produced 2\)/);
  assert.match(e.q('native-overlay-notice').textContent,/splitting the connected floor after rounding/);
  assert.match(e.q('native-overlay-notice').textContent,/Endpoints only/);
  assert.equal(calls.length,0);
});

test('joined preview identifies floor components separately from the two modeled Spaces',()=>{
  const {e}=draftEditor();
  const trace={joined:true,checked_components:3,stage:'rounded',endpoints:[{x:1,y:2},{x:9,y:2}],
    span_count:3,piece_count:6,reason:null};
  const report={status:'blocked',first_edit:{segments:[],candidate:{kind:'split',segments:[3],
    completed:['Kitchen','Dining'],groups:[['Kitchen'],['Dining']],trace,detached_kept:2,checked_percent:94}}};
  e._renderFirstEdit(report);
  assert.match(e._trialSummary(trace),/Joined rounded stroke.*6 piece\(s\) across 3 checked components/);
  assert.match(e.q('native-first').textContent,/One stroke across 3 connected floor components; two projected Space groups/);
  assert.match(e.q('native-first').textContent,/2 detached piece\(s\) kept whole/);
});

test('four floor pieces are reported as two published zones even if rounding fails',()=>{
  const {e}=draftEditor();
  const trace={joined:true,stage:'rounded',endpoints:[{x:1,y:2},{x:9,y:2}],span_count:3,piece_count:4,
    published_space_groups:[['Kitchen'],['Dining room']],published_side_piece_counts:[3,1],reason:'rounding_moves_boundary'};
  const text=e._trialSummary(trace);
  assert.match(text,/4 piece\(s\) from the checked component/);
  assert.match(text,/Published grouping: two zones \(Kitchen: 3 floor piece\(s\) \/ Dining room: 1 floor piece\(s\)\)/);
  assert.match(text,/rounded line moves the published boundary/);
});

test('grid equivalence is diagnostic and changed-cell or ownership overlays stay readable',()=>{
  const {e}=draftEditor();
  const trial={joined:true,stage:'rounded',endpoints:[{x:1,y:2},{x:9,y:2}],crossings:[],span_count:0,piece_count:2,
    reason:'rounding_moves_boundary',grid_comparison:{status:'equivalent',changed:0,ambiguous:0,partial:0,marks:[]}};
  assert.match(e._trialSummary(trial),/Grid-equivalent.*0 changed floor-cell owners.*Exact boundary check still blocked/);
  trial.grid_comparison={status:'changed',changed:1,ambiguous:1,partial:0,cell_size:4,
    marks:[{kind:'changed',x:4,y:8},{kind:'ambiguous',x:8,y:8}]};
  const sketch=e.q('sketch');e._drawNativeTrial(trial,sketch);
  assert.deepEqual(sketch.children.filter(el=>el.tag==='rect').map(el=>el.attributes.fill),['#e11d48','#f97316']);
  assert.match(e.q('native-overlay-notice').textContent,/1 changed floor-cell owner\(s\), 1 ambiguous/);
  sketch.replaceChildren();
  trial.stage='published';trial.reason='crosses_area';delete trial.grid_comparison;
  trial.ownership_difference={status:'measured',patches:[{published:['Kitchen'],proposed:['Dining'],area_px2:1,
    polygons:[[[{x:1,y:2},{x:2,y:2},{x:2,y:3},{x:1,y:3}]]]}]};
  e._drawNativeTrial(trial,sketch);
  assert.ok(sketch.children.some(el=>el.tag==='path'&&el.attributes.fill==='#d946ef'));
  assert.match(e.q('native-overlay-notice').textContent,/Kitchen → Dining: 1 map px²/);
  assert.match(e.q('native-overlay-notice').textContent,/Read-only preview/);
});

test('grid-verified preview labels both comparisons and never claims an exact projected Space',()=>{
  const {e,calls}=draftEditor();
  const grid={status:'equivalent',changed:0,ambiguous:0,partial:0,marks:[]};
  const trace={joined:true,stage:'rounded',endpoints:[{x:1,y:2},{x:9,y:2}],span_count:3,piece_count:4,
    published_grid_comparison:grid,grid_comparison:grid,grid_preview_verified:true};
  const report={status:'blocked',first_edit:{segments:[],candidate:{kind:'split',segments:[3],verification:'grid',
    groups:[['Kitchen'],['Dining Room']],completed:[],trace,detached_kept:2,checked_percent:98}}};
  e._renderFirstEdit(report);
  assert.match(e.q('native-first').textContent,/Grid-verified preview candidate.*Divide robot segment\(s\) 3/);
  assert.match(e.q('native-first').textContent,/2 detached piece\(s\) kept whole/);
  assert.doesNotMatch(e.q('native-first').textContent,/Projected exact Spaces/);
  const text=e._trialSummary(trace);
  assert.match(text,/Unrounded stroke: Grid-equivalent.*Rounded stroke: Grid-equivalent/);
  assert.match(text,/Exact polygon equality is not asserted/);
  assert.equal(calls.length,0);
});

test('native divide payload is display only and hidden when stale or unavailable',()=>{
  const {e,calls}=draftEditor();
  const payload={method:'split_segment', params:{data:[3,1600,5050,1600,4950],need_retry:1}};
  const preview={status:'ready',sent:false,map_flag:0,map_index:111,segment:3,published_revision:9,
    verification:'grid', endpoints_mm:[[1600,5050],[1600,4950]],payload};
  e._renderSplitDryRun({revision:9,split_dry_run:preview});
  assert.equal(e.q('native-split-payload').hidden,false);
  assert.deepEqual(JSON.parse(e.q('native-split-payload').textContent),payload);
  assert.match(e.q('native-split-context').textContent,/Active map flag 0.*V1 map index 111.*published layout 9.*native segment 3/);
  assert.match(e.q('native-split-note').textContent,/was not sent.*final-reply path are unverified/);
  assert.equal(calls.length,0);
  e._renderSplitDryRun({revision:10,split_dry_run:preview});
  assert.equal(e.q('native-split-payload').hidden,true);
  assert.equal(e.q('native-split-payload').textContent,'');
  e._renderSplitDryRun({revision:9,split_dry_run:{status:'unavailable',sent:false,reason:'No verified divide.'}});
  assert.equal(e.q('native-split-context').textContent,'No verified divide.');
  assert.equal(e.q('native-split-payload').hidden,true);
});

test('LAN check sends only a passive bound-device request and does not touch draft or native previews',async()=>{
  const {e,calls}=draftEditor();
  await e._loadRobot();
  assert.match(e.q('native-lan-status').textContent,/without sending a robot command/);
  const original=e._hass.callWS, old=e._data, regions=e.regions;
  let state='connected';
  e._hass.callWS=async msg=>{
    if(msg.type!=='vacuum_manager/room_layout/lan_session')return original(msg);
    calls.push(msg);
    return {build_id:e.testBuild,state};
  };
  await e._checkLanSession();
  assert.deepEqual(JSON.parse(JSON.stringify(calls.at(-1))),{type:'vacuum_manager/room_layout/lan_session'});
  assert.match(e.q('native-lan-status').textContent,/reports a direct LAN session.*This check did not send a robot command/);
  assert.match(e.q('native-lan-status').textContent,/or verify RPC replies or Divide acceptance/);
  assert.equal(e._data,old);
  assert.equal(e.regions,regions);
  assert.equal(e.q('native-report').hidden,true);
  state='not_connected';
  await e._checkLanSession();
  assert.match(e.q('native-lan-status').textContent,/does not currently report a direct LAN session/);
  state='unavailable';
  await e._checkLanSession();
  assert.match(e.q('native-lan-status').textContent,/could not read the direct LAN session state/);
  await e._loadRobot();
  assert.doesNotMatch(e.q('native-lan-status').textContent,/This check did not send a robot command/);
});

test('LAN check clears earlier evidence on version mismatch and never dispatches for a non-admin',async()=>{
  const {e}=draftEditor();
  await e._loadRobot();
  e._lanSession='connected';
  let calls=0;
  e._hass.callWS=async()=>{calls++;return {build_id:'old',state:'connected'};};
  await e._checkLanSession();
  assert.match(e.q('status').textContent,/builds do not match/);
  assert.match(e.q('native-lan-status').textContent,/without sending a robot command/);
  e._hass.user.is_admin=false;
  await e._checkLanSession();
  assert.equal(calls,1);
});

test('Test LAN RPC is explicit, blocks duplicate clicks, and preserves the Divide dry run',async()=>{
  const {e,calls}=draftEditor();
  await e._loadRobot();
  assert.equal(calls.filter(msg=>msg.type==='vacuum_manager/room_layout/lan_rpc').length,0);
  const current=e._data, regions=e.regions;
  const preview={revision:9, status:'blocked', area_matches:[], steps:[], current_segments:[]};
  e._nativeReport=preview;
  // This test isolates the LAN rendering and verifies the report reference is untouched.
  e._renderNative=()=>e._renderLanRpc();
  let finish;
  e._hass.callWS=msg=>{calls.push(msg);return new Promise(resolve=>{finish=resolve;});};
  const waiting=e._testLanRpc();
  assert.equal(e.q('native-lan-rpc').disabled,true);
  assert.match(e.q('native-lan-rpc-status').textContent,/Testing one read-only/);
  await e._testLanRpc();
  assert.deepEqual(JSON.parse(JSON.stringify(calls.filter(msg=>msg.type==='vacuum_manager/room_layout/lan_rpc'))),[
    {type:'vacuum_manager/room_layout/lan_rpc',build_id:e.testBuild}
  ]);
  finish({build_id:e.testBuild,state:'matched',send_attempts:1,request_id:50,reply_id:50});
  await waiting;
  assert.match(e.q('native-lan-rpc-status').textContent,/passed.*matching status reply \(ID 50\).*No retry or MQTT fallback.*Divide was not sent/);
  assert.equal(e._data,current);
  assert.equal(e.regions,regions);
  assert.equal(e._nativeReport,preview);
});

test('LAN RPC never shows a pass from bad evidence or dispatches for a non-admin',async()=>{
  const {e}=draftEditor();
  await e._loadRobot();
  let calls=0, result;
  e._hass.callWS=async()=>{calls++;return result;};
  for(const bad of [{state:'matched',send_attempts:1,request_id:50,reply_id:51},
                    {state:'matched',send_attempts:0,request_id:50,reply_id:50},
                    {state:'timeout',send_attempts:1,request_id:50,reply_id:null}]){
    result={build_id:e.testBuild,...bad};
    await e._testLanRpc();
    assert.doesNotMatch(e.q('native-lan-rpc-status').textContent,/passed/);
  }
  result={build_id:'old',state:'matched',send_attempts:1,request_id:50,reply_id:50};
  await e._testLanRpc();
  assert.match(e.q('status').textContent,/builds do not match/);
  e._hass.user.is_admin=false;
  await e._testLanRpc();
  assert.equal(calls,4);
});

test('the one-time Divide test requires valid LAN evidence and explicit confirmation',async()=>{
  let approved=false, text;
  const {e,calls}=draftEditor(message=>{text=message;return approved;});
  await e._loadRobot();
  e._data.published=true;
  e._data.live_divide_enabled=true;
  const dry={status:'ready',map_flag:0,map_index:1,published_revision:7,segment:3,endpoints_mm:[[10,20],[30,40]]};
  e._nativeReport={revision:7,native_divide_test:null,divide_test_stamp:'fixture',split_dry_run:dry};
  e._renderNative=()=>e._renderDivideTest();
  const receipt={state:'complete',status:'unknown',retry_ack_seen:true,send_attempts:1,request_id:6,
    readback:{state:'verified',segments:[3,8],cells_compared:21}};
  let finish;
  e._hass.callWS=msg=>{calls.push(msg);return new Promise(resolve=>{finish=resolve;});};
  const originalCount=calls.length;
  await e._testNativeDivide();
  assert.equal(text,undefined);
  e._lanRpc={state:'matched',send_attempts:1,reply_id:5,request_id:5};
  await e._testNativeDivide();
  assert.match(text,/ONE real Divide.*\n\nMap flag 0, V1 index 1, layout 7, segment 3\n\(10, 20\) → \(30, 40\) mm/);
  assert.equal(calls.length,originalCount);
  approved=true;
  const waiting=e._testNativeDivide();
  assert.equal(e.q('native-divide-test').disabled,true);
  await e._testNativeDivide();
  assert.equal(calls.length,originalCount+1);
  assert.deepEqual(JSON.parse(JSON.stringify(calls.at(-1))),{type:'vacuum_manager/room_layout/robot_draft',
    action:'native_divide_test',signature:'frame',footprint:'footprint',revision:0,build_id:e.testBuild,
    published_revision:7,divide_test_stamp:'fixture',confirmation:'SEND ONE DIVIDE'});
  finish(receipt);
  await waiting;
  assert.match(e.q('native-divide-result').textContent,/retry acknowledgment seen.*no recognized terminal reply.*intended split verified.*segments 3 and 8/);
  assert.equal(e.q('native-divide-test').disabled,true);
});

test('a split observed on common floor is not a verified Divide',()=>{
  const {e}=draftEditor();
  e._divideTest={state:'complete',status:'accepted',request_id:3,readback:{state:'split_observed',
    segments:[3,6],comparison_scope:'common_floor',footprint:'differs',boundary:'changed'}};
  e._renderDivideTest();
  const text=e.q('native-divide-result').textContent;
  assert.match(text,/terminal OK.*two segments observed \(3 and 6\) on shared floor; footprint changed; boundary differs.*Still unconfirmed/);
  assert.doesNotMatch(text,/intended split verified/);
});

const diagnosticFixture = build_id => ({build_id, freshness:'refreshed', active_flag:0, map_index:1,
  map_sequence:8, frame:[30,100,5,1,4], size:[20,4], scan_cells:0, unknown_cells:0,
  comparison:{draft_revision:3,published_revision:9,draft_frame:'match',draft_footprint:'differs',
    published_frame:'match',published_footprint:'differs',published_binding_calibration:'match',published_size:[20,4]},
  divide_receipt:{state:'complete',status:'accepted',segment:3,send_attempts:1,retry_ack_seen:true,
    readback:'map_changed',unconfirmed:true,published_revision:8,baseline_recorded:false},overlap_status:'compared',
  segments:[{id:4,name:'Dining',map_room:true,table_entry:true,area_px2:48,component_count:2,
    published_overlaps:[{area_name:'Dining',px2:32},{area_name:'Kitchen',px2:16}],
    small_pieces:[{bounds:[0,0,4,4],area_px2:16,published_overlaps:[{area_name:'Kitchen',px2:16}]}]}]});

test('diagnostics click has adjacent progress and needs neither a usable editor frame nor a published revision',async()=>{
  const {e,calls}=draftEditor();
  const working=e.regions;
  e._data=null;e._source=null;e._needsRefresh=true;
  e._bindRobot();e._renderNativeDiagnostics();
  let finish;
  e._hass.callWS=request=>{calls.push(request);return new Promise(resolve=>{finish=resolve;});};
  const button=e.q('native-diag-read'),waiting=button.onclick();
  assert.equal(e.q('native-diagnostics').hidden,false);
  assert.equal(button.disabled,true);
  assert.match(e.q('native-diag-status').textContent,/Reading the active Roborock map and room table/);
  await button.onclick();
  assert.deepEqual(JSON.parse(JSON.stringify(calls)),[
    {type:'vacuum_manager/room_layout/native_map_diagnostics',build_id:e.testBuild}]);
  finish(diagnosticFixture(e.testBuild));
  await waiting;
  assert.equal(button.disabled,false);
  assert.equal(e.regions,working);
  assert.equal(e.q('native-diag-report').hidden,false);
  assert.match(e.q('native-diag-map').textContent,/Active map flag 0; V1 index 1/);
  assert.match(e.q('native-diag-comparison').children[0].textContent,/Saved draft 3: .*footprint differs/);
  assert.match(e.q('native-diag-segments').children[0].children[0].children[0].textContent,/published overlap: Kitchen: 16 px²/);
  assert.match(e.q('native-diag-receipt').textContent,/Still unconfirmed/);
  assert.match(e.q('native-diag-divide-evidence').textContent,/Original published revision: 8.*No saved pre-Divide geometry.*Refreshed native geometry.*published layout 9/);
  assert.equal(e._nativeReport,undefined);
});

test('diagnostics shows cached fallback, build error and browser timeout without a silent retry',async()=>{
  let timeout,clears=0;
  const timers={setTimeout:(callback,ms)=>{assert.equal(ms,35000);timeout=callback;return 1;},
    clearTimeout:()=>{clears++;}};
  const {e,calls}=draftEditor(undefined,timers);
  const data=diagnosticFixture(e.testBuild);
  e._hass.callWS=async()=>({...data,freshness:'cached',warning:'No refresh was requested.'});
  await e._readNativeDiagnostics();
  assert.match(e.q('native-diag-status').textContent,/Cached result only. No refresh was requested/);
  assert.match(e.q('native-diag-divide-evidence').textContent,/Cached native geometry/);
  e._hass.callWS=async()=>({...data,build_id:'older'});
  await e._readNativeDiagnostics();
  assert.match(e.q('native-diag-status').textContent,/builds do not match/);
  assert.equal(e.q('native-diag-report').hidden,true);
  let late;
  e._hass.callWS=request=>{calls.push(request);return new Promise(resolve=>{late=resolve;});};
  const waiting=e._readNativeDiagnostics();
  timeout();await waiting;
  assert.match(e.q('native-diag-status').textContent,/No response.*35 seconds/);
  assert.equal(e.q('native-diag-read').disabled,false);
  late(data);await Promise.resolve();
  assert.equal(e.q('native-diag-report').hidden,true);
  assert.equal(calls.length,1);
  assert.equal(clears,3);
});

test('sync preflight errors appear by its button and the read-only release cannot arm Divide',async()=>{
  const {e}=draftEditor(()=>{throw new Error('must not confirm');});
  await e._loadRobot();
  e._bindRobot();
  e._hass.callWS=async()=>{throw new Error('The refreshed map or footprint no longer matches.');};
  const waiting=e.q('native-check').onclick();
  assert.match(e.q('native-check-status').textContent,/Reading the active Roborock map and room names/);
  await waiting;
  assert.match(e.q('native-check-status').textContent,/footprint no longer matches.*Native Map Diagnostics/);
  e._data.published=true;e._data.live_divide_enabled=false;
  e._nativeReport={revision:7,divide_test_stamp:'old',split_dry_run:{status:'ready'}};
  e._lanRpc={state:'matched',request_id:6,reply_id:6,send_attempts:1};
  e._renderDivideTest();
  assert.equal(e.q('native-divide-test').hidden,true);
  assert.equal(e.q('native-divide-test').disabled,true);
  await e._testNativeDivide();
});

function recoveryFixture(build){
  const mask=(px2,polygons=[])=>({px2,polygons});
  const room=(name,assignment='area')=>({name,assignment,polygons:outline,label:{x:2,y:4}});
  const ref={state:'ready',footprint:'differs',gaps:mask(4,clipped),overlaps:mask(2,clipped),outside:mask(1,clipped)};
  return {...diagnosticFixture(build),size:[12,10],recovery:{image:'QQ==',unresolved_cells:0,
    references:{published:{...ref,revision:9,rooms:[room('Kitchen'),room('Dining')]},
      draft:{...ref,revision:2,rooms:[room('Hall','pending'),room(null,'unassigned'),room('deleted_id','missing')]}},
    native_intersections:{state:'ready',outlines:{6:outline},
      choices:[{...mask(16,clipped),segment:6,area_name:'Kitchen',larger_overlap_area:'Dining'}]}}};
}

test('recovery preview switches saved references and highlights exact native intersections without editing',async()=>{
  const {e,calls}=draftEditor();
  e._bindRobot();
  const working=e.regions, source=e._source, data=e._data;
  e.dirty=true;
  e._hass.callWS=async msg=>{calls.push(msg);return recoveryFixture(e.testBuild);};
  await e.q('native-diag-read').onclick();
  assert.equal(e.q('recovery-preview').hidden,false);
  assert.match(e.q('recovery-references').children[0].textContent,/Published layout 9: frame verified; footprint differs/);
  assert.match(e.q('recovery-coverage').textContent,/4 px² uncovered \(yellow\); 2 px² covered by multiple saved outlines \(red\).*1 px² \(gray dashes\)/);
  assert.equal(e.q('recovery-map').attributes.viewBox,'0 0 12 10');
  assert.equal(e.q('map').image,undefined);
  assert.deepEqual(e.q('recovery-areas').children.map(li=>li.textContent),['Kitchen','Dining']);
  const selector=e.q('recovery-native');
  assert.match(selector.children[1].label,/Segment 6 .* Kitchen .* mostly overlaps Dining/);
  selector.value='0';selector.onchange();
  assert.match(e.q('recovery-native-detail').textContent,/segment 6 ∩ published Kitchen.*not verified native ownership/);
  assert.ok(e.q('recovery-layers').children.some(child=>child.attributes.fill==='#bd55f5'));
  assert.ok(e.q('recovery-layers').children.some(child=>child.attributes.stroke==='#00d5ee'));
  assert.match(e.q('recovery-native-detail').textContent,/Cyan: current native segment outline.*mostly overlaps Dining but extends into Kitchen/);
  const ref=e.q('recovery-reference');ref.value='draft';ref.onchange();
  assert.equal(selector.hidden,true);
  assert.equal(e.q('recovery-layers').children.some(child=>child.attributes.fill==='#bd55f5'),false);
  assert.deepEqual(e.q('recovery-areas').children.map(li=>li.textContent),['Hall (pending new Area)','Unassigned','deleted_id (Area no longer found)']);
  assert.equal(e.regions,working);assert.equal(e._source,source);assert.equal(e._data,data);assert.equal(e.dirty,true);
  assert.equal(calls.length,1);
});

test('a new read clears the prior recovery overlay and leaves unverified references off the map',async()=>{
  const {e}=draftEditor();
  const report=recoveryFixture(e.testBuild);
  e._hass.callWS=async()=>report;
  await e._readNativeDiagnostics();
  assert.equal(e.q('recovery-preview').hidden,false);
  assert.ok(e.q('recovery-map').image.attributes.href);
  report.recovery={references:{published:{state:'frame_not_verified',revision:9},draft:{state:'not_saved'}}};
  await e._readNativeDiagnostics();
  assert.equal(e.q('recovery-preview').hidden,true);
  assert.equal(e.q('recovery-layers').children.length,0);
  assert.equal(e.q('recovery-map').image.attributes.href,undefined);
  assert.match(e.q('recovery-references').children[0].textContent,/binding not verified; no overlay/);
  assert.equal(e.q('native-diag-report').hidden,false);
});

test('recovery refuses a mismatched diagnostic image independently of the receipt and segment report',async()=>{
  const {e}=draftEditor();
  e._hass.callWS=async()=>({...recoveryFixture(e.testBuild),size:[13,10]});
  await e._readNativeDiagnostics();
  assert.equal(e.q('recovery-preview').hidden,true);
  assert.match(e.q('recovery-status').textContent,/image does not match the diagnostic map dimensions/);
  assert.match(e.q('native-diag-receipt').textContent,/Still unconfirmed/);
  assert.match(e.q('native-diag-divide-evidence').textContent,/Original published revision: 8.*No saved pre-Divide geometry.*Refreshed native geometry.*published layout 9/);
  assert.equal(e.q('native-diag-report').hidden,false);
});

function repairFixture(build){
  const data=recoveryFixture(build), ref=data.recovery.references.published;
  const shape=(x0,x1)=>[[[{x:x0,y:0},{x:x1,y:0},{x:x1,y:6},{x:x0,y:6}]]];
  const parts=[[0,2,[0],12],[4,6,[0,1],12],[10,11,[],6]];
  ref.repair={state:'ready',rooms:[{polygons:shape(2,4),label:{x:3,y:3}},
    {polygons:shape(6,10),label:{x:8,y:3}},{polygons:[],label:null}],
    gaps:parts.map(([x0,x1,rooms,px2])=>({polygons:shape(x0,x1),label:{x:(x0+x1)/2,y:3},rooms,px2}))};
  ref.gaps={px2:30,polygons:parts.flatMap(([x0,x1])=>shape(x0,x1))};
  ref.rooms.push({...ref.rooms[1],name:'Hall'});
  return data;
}

test('published repair preview trims outlines, exposes gap choices and leaves editor state untouched',async()=>{
  const {e,calls}=draftEditor();
  e._bindRobot();e.dirty=true;
  const source=e._source, editable=e.regions, data=e._data;
  const report=repairFixture(e.testBuild), unchanged=JSON.stringify(report);
  e._hass.callWS=async msg=>{calls.push(msg);return report;};
  await e.q('native-diag-read').onclick();
  const toggle=e.q('recovery-repair-toggle'),gap=e.q('recovery-gap'),owner=e.q('recovery-gap-room');
  const coverage=()=>e.q('recovery-coverage').textContent;
  const paths=()=>e.q('recovery-layers').children.filter(n=>n.tag==='path');
  const strokes=color=>paths().filter(n=>n.attributes.stroke===color).length;
  assert.match(coverage(),/30 px² uncovered/);
  assert.equal(toggle.hidden,false);
  assert.equal(strokes('#64748b'),1);
  toggle.onclick();
  assert.equal(toggle.attributes['aria-pressed'],'true');
  assert.equal(e.q('recovery-native').hidden,true);
  assert.match(coverage(),/18 px² uncovered.*2 px² covered by multiple outlines.*0 px² outside known floor/);
  assert.equal(strokes('#64748b'),0);
  assert.equal(strokes('#ffdc3d'),2);
  assert.equal(strokes('#1ac68e'),1);
  assert.equal(strokes('#f53131'),1);
  assert.deepEqual(e.q('recovery-areas').children.map(n=>n.textContent),['Kitchen','Dining','Hall — no floor in proposal']);
  assert.equal(gap.value,'1');
  assert.deepEqual(owner.children.map(n=>n.label),['Leave unresolved','1. Kitchen','2. Dining']);
  owner.value='2';owner.onchange(); // An unrelated room cannot be applied.
  assert.match(coverage(),/18 px² uncovered/);
  owner.value='1';owner.onchange();
  assert.match(coverage(),/6 px² uncovered.*2 gap patch\(es\) filled; 1 unresolved/);
  assert.equal(strokes('#1ac68e'),2);
  assert.ok(e.q('recovery-layers').children.some(n=>n.textContent==='Gap 2 → 2'));
  gap.value='0';gap.onchange();
  assert.equal(owner.hidden,true);
  assert.match(e.q('recovery-gap-detail').textContent,/proposed for 1\. Kitchen/);
  gap.value='2';gap.onchange();
  assert.equal(owner.hidden,false);
  assert.equal(owner.value,'');
  assert.match(e.q('recovery-gap-detail').textContent,/has no adjacent room/);
  assert.deepEqual(owner.children.map(n=>n.label),['Leave unresolved','1. Kitchen','2. Dining','3. Hall']);
  owner.value='0';owner.onchange();
  assert.match(coverage(),/0 px² uncovered/);
  owner.value='';owner.onchange();
  assert.match(coverage(),/6 px² uncovered/);
  gap.value='1';gap.onchange();
  assert.equal(owner.value,'1');
  owner.value='';owner.onchange();
  assert.match(coverage(),/18 px² uncovered/);
  owner.value='0';owner.onchange();
  toggle.onclick();
  assert.match(coverage(),/30 px² uncovered/);
  assert.equal(e.q('recovery-native').hidden,false);
  toggle.onclick();
  assert.match(coverage(),/6 px² uncovered/);
  const ref=e.q('recovery-reference');ref.value='draft';ref.onchange();
  assert.equal(toggle.hidden,true);
  ref.value='published';ref.onchange();toggle.onclick();
  assert.match(coverage(),/18 px² uncovered/);
  owner.value='1';owner.onchange();
  await e.q('native-diag-read').onclick();
  assert.match(coverage(),/30 px² uncovered/);
  toggle.onclick();
  assert.match(coverage(),/18 px² uncovered/);
  assert.match(e.q('native-diag-receipt').textContent,/Still unconfirmed/);
  assert.equal(JSON.stringify(report),unchanged);
  assert.equal(e._data,data);assert.equal(e._source,source);assert.equal(e.regions,editable);assert.equal(e.dirty,true);
  assert.equal(calls.length,2);
  assert.ok(calls.every(msg=>msg.type.endsWith('/native_map_diagnostics')));
});

test('a cached diagnostic keeps the original preview but explains why repair is unavailable',async()=>{
  const {e}=draftEditor();
  e._bindRobot();
  const report=repairFixture(e.testBuild);
  report.freshness='cached';
  report.recovery.references.published.repair={state:'needs_fresh_map'};
  e._hass.callWS=async()=>report;
  await e.q('native-diag-read').onclick();
  assert.equal(e.q('recovery-preview').hidden,false);
  assert.equal(e.q('recovery-repair-toggle').hidden,true);
  assert.match(e.q('recovery-repair-note').textContent,/needs a fresh diagnostic map read/);
  assert.equal(e.q('recovery-repair-review').hidden,true);
});

function saveRepairFixture(build){
  const report=repairFixture(build),ref=report.recovery.references.published;
  ref.overlaps={px2:0,polygons:[]};
  ref.repair.save={stamp:'fixture-stamp',draft_revision:4};
  return report;
}

function chooseCompleteRepair(e){
  const gap=e.q('recovery-gap'),owner=e.q('recovery-gap-room');
  gap.value='1';gap.onchange();owner.value='1';owner.onchange();
  gap.value='2';gap.onchange();owner.value='2';owner.onchange();
}

test('saving a reviewed repair confirms replacement, sends choices only and reopens the draft without publishing',async()=>{
  const questions=[];
  let confirm=false;
  const {e,calls}=draftEditor(question=>{questions.push(question);return confirm;});
  const report=saveRepairFixture(e.testBuild);
  e._bindRobot();
  let finish,reloads=0;
  e._loadRobot=async()=>{reloads++;};
  e._hass.callWS=msg=>{
    calls.push(msg);
    if(msg.type.endsWith('/native_map_diagnostics'))return Promise.resolve(report);
    assert.match(msg.type,/save_repair_draft$/);
    return new Promise(resolve=>{finish=resolve;});
  };
  await e.q('native-diag-read').onclick();
  e.q('recovery-repair-toggle').onclick();
  const save=e.q('recovery-save-repair');
  assert.equal(save.disabled,true);
  assert.match(e.q('recovery-save-note').textContent,/Assign every remaining yellow gap/);
  chooseCompleteRepair(e);
  assert.match(e.q('recovery-coverage').textContent,/0 px² uncovered.*0 unresolved/);
  assert.deepEqual(e.q('recovery-areas').children.map(n=>n.textContent),['Kitchen','Dining','Hall']);
  e.dirty=true;e._render();
  assert.equal(save.disabled,true);
  assert.match(e.q('recovery-save-note').textContent,/current editor changes/);
  await save.onclick();
  assert.equal(questions.length,0);
  e.dirty=false;e._render();
  assert.equal(save.disabled,false);
  await save.onclick();
  assert.match(questions[0],/Replace saved draft 4.*published layout 9/);
  assert.equal(calls.length,1);
  confirm=true;
  const waiting=save.onclick();
  assert.equal(save.disabled,true);
  assert.equal(e.q('native-diag-read').disabled,true);
  assert.equal(e.q('recovery-gap-room').disabled,true);
  await save.onclick();
  assert.equal(calls.length,2);
  assert.deepEqual(JSON.parse(JSON.stringify(calls[1])),{
    type:'vacuum_manager/room_layout/save_repair_draft',build_id:e.testBuild,
    stamp:'fixture-stamp',draft_revision:4,published_revision:9,choices:[[1,1],[2,2]],
  });
  finish({draft_revision:5,published_revision:9});await waiting;
  assert.equal(reloads,1);
  assert.match(e.q('recovery-save-status').textContent,/Saved repair as draft 5.*published layout 9 and the Roborock map are unchanged/i);
  assert.equal(save.disabled,true);
  assert.match(e.q('native-diag-receipt').textContent,/Still unconfirmed/);
});

test('a stale repair error does not reload, retry or silently discard review choices',async()=>{
  const {e,calls}=draftEditor();
  const report=saveRepairFixture(e.testBuild);
  e._bindRobot();
  e._loadRobot=async()=>{throw new Error('A failed save must not reload.');};
  e._hass.callWS=async msg=>{
    calls.push(msg);
    if(msg.type.endsWith('/native_map_diagnostics'))return report;
    throw new Error('The floor changed. Read diagnostics again before saving.');
  };
  await e.q('native-diag-read').onclick();e.q('recovery-repair-toggle').onclick();
  chooseCompleteRepair(e);
  await e.q('recovery-save-repair').onclick();
  assert.match(e.q('recovery-save-status').textContent,/floor changed/);
  assert.equal(e.q('recovery-save-repair').disabled,true);
  assert.equal(e.q('recovery-gap-room').value,'2');
  await e.q('recovery-save-repair').onclick();
  assert.equal(calls.length,2);
  await e.q('native-diag-read').onclick();e.q('recovery-repair-toggle').onclick();
  assert.match(e.q('recovery-coverage').textContent,/2 unresolved/);
  assert.equal(e.q('recovery-gap-room').value,'');
});

test('read-only sequence shows divides, merge primary and blockers, and numbers resolved rooms consecutively',async()=>{
  const {e,calls}=draftEditor();e._bindRobot();
  const report=recoveryFixture(e.testBuild),refs=report.recovery.references;
  // Keep one unrelated target unresolved between the Kitchen and Dining in
  // the original display order, to verify dense numbering in the projection.
  refs.published.rooms.splice(1,0,{...refs.published.rooms[0],name:'Hall'});
  refs.published.sequence={state:'partial',target_count:3,divide_order:'smallest_valid_first',steps:[
    {kind:'divide',inputs:['N6'],outputs:['P1a','P1b'],outputs_rooms:[[1],[3]],grid_only:true,
      detached_pieces:1,cut_piece_counts:[1,2],affected_floor_cells:2,lookahead_reordered:true,
      grid_detached:[{component:2,room:1,cells:2,other_px2:4}],checked_components:2,endpoints_mm:[[100,200],[100,300]],lines:[[{x:4,y:0},{x:4,y:6}]]},
    {kind:'merge',inputs:['N3','P1a'],outputs:['P2'],outputs_rooms:[[1]],primary:'N3',lines:[[{x:3,y:0},{x:3,y:6}]]}],
    blockers:[{segment:null,px2:4,rooms:[2],polygons:outline,checks:[{reason:'unsegmented',count:1}]}],
    final:[{room:1,ref:'P2',primary:'N3'},{room:3,ref:'P1b',primary:'P1b'}]};
  refs.draft.sequence={state:'target_coverage'};
  e._hass.callWS=async msg=>{calls.push(msg);return report;};
  await e.q('native-diag-read').onclick();
  const details=e.q('recovery-sequence'), overlay=e.q('recovery-sequence-overlay');
  assert.equal(details.hidden,false);
  assert.match(e.q('recovery-sequence-summary').textContent,/Partial preview.*1 divide\(s\), 1 merge\(s\); 2 of 3.*Conditional/);
  const steps=e.q('recovery-sequence-steps').children.map(item=>item.textContent);
  assert.match(steps[0],/Divide N6.*P1a \(1\. Kitchen\).*cell-centre match only.*detached piece.*1 \+ 2 cut pieces/);
  assert.match(steps[0],/2 native floor cells.*blocked a follow-on divide.*component 2: all 2 native cell centres/);
  assert.match(e.q('recovery-sequence-summary').textContent,/smaller output by native floor-cell count/);
  assert.match(steps[0],/one stroke across 2 components/);
  assert.match(steps[1],/Merge N3 \+ P1a.*largest starting fragment N3/);
  assert.match(e.q('recovery-sequence-blocks').children[0].textContent,/Unsegmented floor.*2\. Hall.*no current Roborock segment ID/);
  details.open=true;details.ontoggle();
  overlay.value='s0';overlay.onchange();
  assert.ok(e.q('recovery-layers').children.some(n=>n.attributes.stroke==='#58e9ff'));
  overlay.value='s1';overlay.onchange();
  assert.ok(e.q('recovery-layers').children.some(n=>n.attributes.stroke==='#ffd464'));
  overlay.value='b0';overlay.onchange();
  assert.ok(e.q('recovery-layers').children.some(n=>n.attributes.fill==='#ff8a33'));
  overlay.value='final';overlay.onchange();
  assert.deepEqual(e.q('recovery-areas').children.map(n=>n.textContent),['Kitchen \u2014 projected P2','Dining \u2014 projected P1b']);
  assert.deepEqual(e.q('recovery-layers').children.filter(n=>n.tag==='text').map(n=>n.textContent),['1','2']);
  const ref=e.q('recovery-reference');ref.value='draft';ref.onchange();
  assert.equal(overlay.value,'');
  assert.match(e.q('recovery-sequence-summary').textContent,/target has gaps, overlaps or outside-floor geometry/);
  assert.deepEqual(calls.map(call=>call.type),['vacuum_manager/room_layout/native_map_diagnostics']);
});

test('sequence rejection review draws evidence and never invokes another request or edits rooms',async()=>{
  const {e,calls}=draftEditor();e._bindRobot();
  const working=e.regions,report=recoveryFixture(e.testBuild),refs=report.recovery.references;
  const segment={segment:'N5',px2:32,rooms:[1,2],polygons:outline};
  const stroke=[{x:4,y:0},{x:4,y:8}],rounded=[{x:4.1,y:0},{x:4.1,y:8}];
  const sample={component:1,rooms:[1,2],stage:'rounded',stroke,rounded};
  const detached={number:2,px2:8,polygons:clipped,outputs_rooms:[[1],[2]]};
  refs.published.sequence={state:'blocked',target_count:3,steps:[],final:[],blockers:[
    {...segment,checks:[{reason:'crosses_area',count:1},{reason:'detached_owner_unresolved',count:4}],rejections:{omitted:2,samples:[
      {...sample,reason:'crosses_area',ownership:{status:'split_rooms',patches:[
        {room:1,side:1,px2:2,polygons:clipped},{room:1,side:2,px2:3,polygons:clipped}]}},
      {...sample,reason:'detached_owner_unresolved',detached:{...detached,status:'target_absent_from_outputs',rooms:[{room:3,px2:8}]}},
      {...sample,reason:'detached_owner_unresolved',geometry_omitted:true,detached:{...detached,status:'mixed_target_rooms',
        polygons:[],rooms:[{room:1,px2:3},{room:3,px2:5}],largest_overlap_absent_room:3,
        cell_centres:{total:2,ambiguous:1,rooms:[{room:1,count:0},{room:3,count:1}]},
        cell_marks:{cell_size:4,mark_count:3,marks:[{x:4,y:0,kind:'minority',room:3},{x:8,y:0,kind:'ambiguous'}]}}},
    ]}},
    {...segment,segment:'N6',checks:[{reason:'no_straight_transition',count:1}],rejections:{omitted:0,samples:[
      {reason:'no_straight_transition',component:2,rooms:[1,2],component_polygons:clipped},
      {...sample,reason:'joined_sides_conflict',alternative:'joined',target_component:2},
      {...sample,reason:'focus_room_not_separated',alternative:'focus',focus_room:3},
    ]}},
  ]};
  refs.published.rooms.push({...refs.published.rooms[0],name:'Hallway'});
  refs.draft.sequence={state:'target_coverage'};
  e._hass.callWS=async msg=>{calls.push(msg);return report;};
  await e.q('native-diag-read').onclick();
  const details=e.q('recovery-sequence'),select=e.q('recovery-sequence-overlay'),note=e.q('recovery-sequence-note');
  const layers=e.q('recovery-layers');
  details.open=true;details.ontoggle();
  assert.match(e.q('recovery-sequence-blocks').children[0].textContent,/2 rejected check\(s\) omitted/);
  assert.match(select.children.find(o=>o.value==='r0').label,/N5.*Rejected cut.*component 1/);
  assert.match(select.children.find(o=>o.value==='r3').label,/N6.*No cut.*component 2/);
  select.value='r0';select.onchange();
  assert.match(note.textContent,/White dashes.*Cyan.*same target room on opposite sides.*Kitchen: 2 px².*Kitchen: 3 px²/);
  assert.ok(layers.children.some(n=>n.attributes.stroke==='#fff'&&n.attributes['stroke-dasharray']==='6 4'));
  assert.ok(layers.children.some(n=>n.attributes.stroke==='#67e8f9'));
  assert.ok(layers.children.some(n=>n.attributes.fill==='#e879f9'));
  assert.ok(layers.children.some(n=>n.attributes.fill==='#a78bfa'));
  select.value='r1';select.onchange();
  assert.match(note.textContent,/First blocking detached piece.*entirely in one.*absent from both.*Hallway \(8 px²\).*Kitchen \/ 2\. Dining/);
  assert.ok(layers.children.some(n=>n.attributes.fill==='#fbbf24'&&n.attributes['stroke-dasharray']==='7 4'));
  select.value='r2';select.onchange();
  assert.match(note.textContent,/overlaps multiple saved target rooms.*largest saved overlap, 3\. Hallway, is absent.*Kitchen \(0\).*Hallway \(1\).*1 ambiguous.*Lime squares.*Orange squares.*Showing 2 of 3.*Some geometry exceeds overlay limits/);
  assert.equal(layers.children.some(n=>n.attributes.fill==='#fbbf24'),false);
  assert.ok(layers.children.some(n=>n.tag==='rect'&&n.attributes.fill==='#a3e635'&&n.attributes.x==='4'));
  assert.ok(layers.children.some(n=>n.tag==='rect'&&n.attributes.fill==='#f97316'));
  select.value='r3';select.onchange();
  assert.match(note.textContent,/No stroke was generated.*orange outlines the floor.*nothing was sent/);
  assert.equal(layers.children.some(n=>n.tag==='polyline'),false);
  assert.match(select.children.find(o=>o.value==='r4').label,/N6.*Joined trial/);
  select.value='r4';select.onchange();
  assert.match(note.textContent,/Joined trial with component 2.*nothing was sent/);
  assert.match(select.children.find(o=>o.value==='r5').label,/N6.*Room-first trial/);
  select.value='r5';select.onchange();
  assert.match(note.textContent,/Room-first trial to isolate 3\. Hallway.*nothing was sent/);
  const ref=e.q('recovery-reference');ref.value='draft';ref.onchange();
  assert.equal(select.value,'');
  assert.equal(note.textContent,'');
  assert.equal(e.regions,working);
  assert.deepEqual(calls.map(call=>call.type),['vacuum_manager/room_layout/native_map_diagnostics']);
});

test('conditional room-first review keeps two intact islands out of planned steps and makes no writes',async()=>{
  const {e,calls}=draftEditor();e._bindRobot();
  const working=e.regions, report=recoveryFixture(e.testBuild), ref=report.recovery.references.published;
  ref.rooms.push({...ref.rooms[0],name:'Living room'});
  const followup={reason:'crosses_area',component:1,rooms:[2,3],initial_output:2,prior_divides:1,
    component_key:'0123456789ab',component_polygons:clipped,stage:'published',stroke:[{x:9,y:0},{x:9,y:8}],
    ownership:{status:'split_rooms',patches:[{room:3,side:1,px2:8,polygons:clipped},{room:3,side:2,px2:4,polygons:clipped}]}};
  ref.sequence={state:'blocked',target_count:3,steps:[],final:[],blockers:[{
    segment:'N5',px2:32,rooms:[1,2,3],polygons:outline,checks:[{reason:'detached_owner_unresolved',count:1}],
    rejections:{omitted:0,samples:[{reason:'detached_owner_unresolved',alternative:'focus',focus_room:1,
      component:2,rooms:[1,2],stage:'rounded',stroke:[{x:4,y:0},{x:4,y:8}],rounded:[{x:4.1,y:0},{x:4.1,y:8}],
      conditional_detached:{grid_only:true,total_placements:'4',not_evaluated:'0',outputs_rooms:[[1],[2]],
        pieces:[{number:4,room:3,cells:74,px2:1184,polygons:clipped},
          {number:5,room:3,cells:68,px2:1088,polygons:outline}],outcomes:[
          {placement:'1',components_by_output:[[4,5],[]],state:'no_path_found',divides:[],blocked_rooms:[1,3],reason:'no_divider_within_component'},
          {placement:'2',components_by_output:[[4],[5]],state:'limited',divides:[],
            followup:{reason:'no_straight_transition',component:2,rooms:[1,3],initial_output:1,prior_divides:0,component_polygons:outline}},
          {placement:'3',components_by_output:[[5],[4]],state:'no_path_found',divides:[],followup},
          {placement:'4',components_by_output:[[],[4,5]],state:'path_found',divides:[{outputs_rooms:[[2],[3]],grid_only:false}]},
        ]},
    }]},
  }]};
  e._hass.callWS=async msg=>{calls.push(msg);return report;};
  await e.q('native-diag-read').onclick();
  const details=e.q('recovery-sequence'),select=e.q('recovery-sequence-overlay');
  details.open=true;details.ontoggle();
  const choice=select.options.find(o=>o.label.includes('Conditional room-first trial'));
  assert.match(choice.label,/N5.*Conditional room-first trial/);
  select.value=choice.value;select.onchange();
  const note=e.q('recovery-sequence-note').textContent;
  assert.match(note,/Cut here: cyan.*Detached pieces \(not cut; native assignment unknown\).*component 4.*74 cells.*component 5.*68 cells/);
  assert.match(note,/cell centres only.*1 of 4 evaluated placements.*4 total; 0 not evaluated; 1 follow-on search\(es\) incomplete/);
  assert.match(note,/Placement 2 .*C4; .*C5.*Placement 3 .*C5; .*C4.*1 follow-on Divide/);
  assert.match(note,/fresh native read-back.*intact piece.*Not counted as a proposed edit, Merge, or resolved room.*nothing was sent/);
  assert.equal(e.q('recovery-sequence-steps').children.length,0);
  const layers=e.q('recovery-layers');
  assert.equal(layers.children.filter(n=>n.attributes.fill==='#fbbf24').length,2);
  assert.deepEqual(layers.children.filter(n=>n.tag==='text'&&/^C[45]$/.test(n.textContent)).map(n=>n.textContent),['C4','C5']);
  const review=ref.sequence.blockers[0].rejections.samples[0].conditional_detached;
  Object.assign(review,{total_placements:'8',not_evaluated:'4'});
  select.onchange();
  assert.match(e.q('recovery-sequence-note').textContent,/8 total; 4 not evaluated.*All placements other than those listed below were not evaluated/);
  const evidenceChoices=select.options.filter(o=>o.value.startsWith('f'));
  assert.equal(evidenceChoices.length,2);
  assert.match(evidenceChoices[0].label,/N5.*Placement 2 follow-on check.*component 2/);
  select.value=evidenceChoices[0].value;select.onchange();
  assert.match(e.q('recovery-sequence-note').textContent,/output 1.*reached a search limit.*No stroke was recorded/);
  assert.equal(layers.children.some(n=>n.tag==='polyline'),false);
  assert.match(evidenceChoices[1].label,/N5.*Placement 3 follow-on cut.*component 1/);
  select.value=evidenceChoices[1].value;select.onchange();
  assert.match(e.q('recovery-sequence-note').textContent,
    /output 2 after 1 further divide.*Connected floor key: 0123456789ab.*Original stroke: \(9\.000, 0\.000\).*Saved rooms split by this stroke: 3\. Living room.*nothing was sent/);
  assert.ok(layers.children.some(n=>n.attributes.fill==='#ff8a33'));
  assert.ok(layers.children.some(n=>n.attributes.stroke==='#fff'&&n.attributes['stroke-dasharray']==='6 4'));
  assert.ok(layers.children.some(n=>n.attributes.fill==='#e879f9'));
  assert.ok(layers.children.some(n=>n.attributes.fill==='#a78bfa'));
  assert.equal(layers.children.some(n=>n.attributes.fill==='#fbbf24'),false);
  assert.equal(e.regions,working);
  assert.deepEqual(calls.map(call=>call.type),['vacuum_manager/room_layout/native_map_diagnostics']);
});


test('nearby endpoint review separates connected matches, segment checks and continuation without writes',async()=>{
  const {e,calls}=draftEditor();e._bindRobot();
  const working=e.regions,report=recoveryFixture(e.testBuild),ref=report.recovery.references.published;
  const line=[{x:4,y:0},{x:4,y:8}],rounded=[{x:4.1,y:0},{x:4.1,y:8}],nearby=[{x:4.05,y:0},{x:4.05,y:8}];
  ref.sequence={state:'blocked',target_count:2,steps:[],final:[],blockers:[{
    segment:'N5',px2:32,rooms:[1,2],polygons:outline,checks:[{reason:'rounding_moves_boundary',count:1}],
    rejections:{omitted:0,samples:[{reason:'rounding_moves_boundary',component:18,rooms:[1,2],stage:'rounded',stroke:line,rounded,
      grid_evidence:{rounded:{status:'ambiguous',compared:30,changed:0,ambiguous:6,partial:1,
        examples:{partial:{row:2,column:3}}}},
      rounding_review:{original_endpoints_mm:[[99,100],[99,200]],available_pairs:80,max_pairs:12,limited:true,trials:[
        {endpoints_mm:[[100,100],[100,200]],state:'rejected',component_match:'grid_only',reason:'detached_owner_unresolved',blocking_component:19},
        {endpoints_mm:[[98,100],[98,200]],state:'segment_match',grid_only:true,line:nearby,
          continuation:{state:'path_found',divide_count:1,grid_only:false}},
        {endpoints_mm:[[99,101],[99,200]],state:'limited',reason:'rounding_moves_boundary',
          grid_evidence:{rounded:{status:'unavailable',reason:'grid_limit'}}},
      ]},
    }]},
  }]};
  e._hass.callWS=async msg=>{calls.push(msg);return report;};
  await e.q('native-diag-read').onclick();
  const details=e.q('recovery-sequence'),select=e.q('recovery-sequence-overlay');
  details.open=true;details.ontoggle();
  const choice=select.options.find(o=>o.label.includes('Nearby endpoint review'));
  assert.match(choice.label,/N5.*component 18/);
  select.value=choice.value;select.onchange();
  const note=e.q('recovery-sequence-note').textContent;
  assert.match(note,/0 changed cell owner.*6 ambiguous centre.*1 affected partial cell.*row 2, column 3/);
  assert.match(note,/Tested 3 of 80.*1 passed whole-segment checks; 1 reached single-target fragments.*search reached a limit/);
  assert.match(note,/connected floor passed.*detached component 19.*whole segment matches at cell centres only; 1 follow-on Divide/);
  assert.match(note,/floor-grid check reached its limit.*No result enters the plan.*nothing was sent/);
  const layers=e.q('recovery-layers');
  assert.ok(layers.children.some(n=>n.attributes.stroke==='#4ade80'&&n.attributes['stroke-dasharray']==='6 4'));
  assert.equal(e.q('recovery-sequence-steps').children.length,0);
  assert.equal(e.regions,working);
  assert.deepEqual(calls.map(call=>call.type),['vacuum_manager/room_layout/native_map_diagnostics']);
});

function witnessEditor(confirm){
  const {e,calls}=draftEditor(confirm);
  Object.assign(e,{_data:{signature:'frame',revision:5},regions:[{id:'dining',area_id:'dining',polygons:outline},
    {id:'kitchen',area_id:'kitchen',polygons:clipped}],selected:'kitchen'});
  const fields={segment:6,map_flag:0,map_index:2,draft_revision:5,room_names:['Dining','Kitchen'],marked_owner:'Kitchen',
    endpoints_mm:[[1600,5300],[1700,5300]],piece:clipped,lines:[[{x:2,y:3},{x:5,y:3}]],detached_pieces:1,
    grid_only:true,stamp:'reviewed'};
  e._hass.callWS=async msg=>{
    calls.push(msg);
    if(msg.action==='preview')return fields;
    if(msg.action==='send')return {state:'complete',segment:6,status:'accepted',send_attempts:1,
      readback:{state:'split_observed',room_mapping:'grid_equivalent',
        output_rooms:[{name:'Dining',segment:8},{name:'Kitchen',segment:6}],
        marked_piece:{state:'wrong_output',segment:8,expected_room:'Kitchen'}}};
    throw new Error(`unexpected action: ${msg.action}`);
  };
  return {e,calls,fields};
}

test('first Divide previews the clicked piece, requires confirmation, and shows actual IDs on misassignment',async()=>{
  let confirm=false, dialog;
  const {e,calls}=witnessEditor(message=>{dialog=message;return confirm;});
  e._bindRobot();e._render();
  assert.equal(e.q('witness-send').hidden,true);
  e._markWitness();
  await e._previewWitness({x:3,y:3});
  assert.equal(calls.length,1);
  assert.equal(calls[0].action,'preview');
  assert.equal(calls[0].zone,'kitchen');
  assert.match(e.q('witness-status').textContent,/N6.*Dining \/ Kitchen.*1600.*Kitchen outline.*yellow piece/);
  assert.equal(e.q('witness-send').disabled,false);
  await e._sendWitness();
  assert.equal(calls.length,1);
  assert.match(dialog,/ONE Divide.*N6 → Dining \/ Kitchen.*piece must belong to Kitchen/s);
  confirm=true;
  await e._sendWitness();
  assert.equal(calls[1].confirmation,'SEND FIRST DIVIDE ONLY');
  assert.equal(calls[1].stamp,'reviewed');
  assert.equal(calls[1].action,'send');
  assert.equal('endpoints_mm' in calls[1],false);
  assert.match(e.q('witness-status').textContent,/not fully verified.*Dining N8.*N8, not the Kitchen output.*No Merge/);
  assert.equal(e.q('witness-send').hidden,true);
  await e._sendWitness();
  assert.equal(calls.length,2);
});

test('saved pending receipt, unsaved changes and changing zones must not expose a send',async()=>{
  const {e,calls}=witnessEditor();
  e.dirty=true;e._markWitness();
  assert.equal(e.mode,undefined);
  e.dirty=false;e._markWitness();
  await e._previewWitness({x:3,y:3});
  e._robotPick('dining');
  await e._sendWitness();
  assert.equal(calls.length,1);
  e._data.native_witness_divide={state:'pending'};e._render();
  assert.equal(e.q('witness-mark').disabled,true);
  assert.match(e.q('witness-status').textContent,/Do not resend/);
});
