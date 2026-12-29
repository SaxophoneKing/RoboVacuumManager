import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {test} from 'node:test';

class FakeElement {
  constructor(tag){this.tag=tag;this.children=[];this.attributes={};this.dataset={};this.style={};}
  setAttribute(key,value){this.attributes[key]=String(value);}
  append(...args){this.children.push(...args);}
  replaceChildren(...args){this.children=args;if(this.tag==='select')this.value=args[0]?.value||'';}
  get options(){return this.children;}
  focus(){}
}
function editor(){
  let element;
  const assets=readFileSync(new URL('../custom_components/vacuum_manager/www/vacuum-manager-rooms.js',import.meta.url),'utf8');
  runInNewContext(assets,{
    HTMLElement:class {},
    customElements:{get:()=>null,define:(name,cls)=>{element=cls;}},
    document:{createElement:tag=>new FakeElement(tag),createElementNS:(_,tag)=>new FakeElement(tag)},
    Option:class {constructor(label,value){Object.assign(this,{label,value});}},
    atob,Blob,URL:{createObjectURL:()=> 'blob:fixture',revokeObjectURL:()=>{}},
    Image:class {naturalWidth=12;naturalHeight=10;async decode(){}},
  });
  const e=Object.create(element.prototype);
  Object.assign(e,{
    _size:[12,10],_source:{identity:'token',outline:[]},dirty:true,newRooms:[],surfaceHints:[],
    regions:[{id:'some',area_id:'kitchen',polygons:outline},{id:'unrelated',area_id:'living',polygons:outline}],
    issues:[{id:'issue',kind:'overlap',number:1,rooms:['some'],areas:['unused'],polygons:[[[{x:0,y:0},{x:6,y:0},{x:0,y:6}]]]}],
    testBuild:assets.match(/^\/\/ .+ build (\w+)/)[1],
    _data:{areas:[{id:'kitchen',name:'Kitchen'},{id:'unused',name:'Available'},{id:'living',name:'Living'}]},
  });
  return e;
}

test('overlap picker orders involved rooms, divider, unused Areas, then Create New Room',()=>{
  const e=editor(),select=e._picker(e.issues[0],true);
  assert.deepEqual(select.children.map(option=>option.value),['','r:some',':divider','a:unused',':new']);
  assert.equal(select.children[2].disabled,true);
  assert.ok(!select.children.some(option=>option.label.includes('Living')));
});

test('map issue path has the exact same ID and label as its assignment row',()=>{
  const e=editor();e.regions=[];e.selected='issue';e.points=[];
  const groups=new Map(['footprint','regions','issues','surface','sketch'].map(id=>[id,new FakeElement('g')]));
  e.q=id=>groups.get(id);
  e._draw();
  const [patch,label]=groups.get('issues').children;
  assert.equal(patch.dataset.issue,e.issues[0].id);
  assert.equal(patch.attributes['fill-rule'],'evenodd');
  assert.equal(label.textContent,'Overlap 1');
});

test('publish remains disabled without a verified coverage result',()=>{
  const e=editor();e.canPublish=false;
  assert.equal(e._publishable(),false);
  e.canPublish=true;
  assert.equal(e._publishable(),true);
  e._source=null;
  assert.equal(e._publishable(),false);
});

const outline=[[[{x:0,y:0},{x:6,y:0},{x:6,y:6},{x:0,y:6}]]];
const clipped=[[[{x:0,y:0},{x:4,y:0},{x:4,y:6},{x:0,y:6}]]];

test('draft and save send room intent, not clipped floor',async()=>{
  const e=editor(),sent=[];
  e._hass={callWS:async msg=>sent.push(msg)};
  e.replaceLayout=false;
  e.regions=[{id:'room',area_id:'kitchen',intent:outline,polygons:clipped}];
  await e._call('draft',e.regions,[],{action:'analyze'});
  await e._call('save',e.regions,[]);
  for(const msg of sent){
    assert.equal(msg.regions[0].polygons,outline);
    assert.equal(msg.regions[0].intent,undefined);
  }
});

function refreshPreview(e,signature='frame'){
  const calls=[];
  e.regions=[{id:'room',area_id:'kitchen',intent:outline,polygons:clipped}];
  e._data={signature:'frame',map_entity:'image.robot',layout:{revision:4,schema:3}};
  e._source.identity='prior';e.replaceLayout=false;e.selected='room';
  const source={identity:'updated',image:'QQ==',size:[12,10],regions:[],issues:[]};
  e._hass={user:{is_admin:true},states:{'image.robot':{state:'new-state'}},callWS:async msg=>{
    calls.push(msg);
    if(msg.type.endsWith('/get'))return {build_id:e.testBuild,signature,map_entity:'image.robot',layout:{revision:4,schema:3},source};
    return {regions:[{...e.regions[0],polygons:outline}],issues:[],can_publish:true};
  }};
  const image=new FakeElement('image'),map=new FakeElement('svg');map.querySelector=()=>image;
  e.q=()=>map;e._render=()=>{};e._setStatus=(message,error)=>{e.testStatus={message,error};};
  return calls;
}

test('refresh retains a draft on the same map frame and recomputes its floor',async()=>{
  const e=editor(),calls=refreshPreview(e);
  await e._load(true);
  assert.equal(calls.length,2);
  assert.equal(calls[1].regions[0].polygons,outline);
  assert.equal(calls[1].footprint,'updated');
  assert.equal(e.regions[0].polygons,outline);
  assert.equal(e.regions[0].area_id,'kitchen');
  assert.equal(e.dirty,true);
  assert.equal(e._source.identity,'updated');
  assert.equal(e._publishable(),true);
});

test('refresh refuses to carry an unsaved draft over a frame change',async()=>{
  const e=editor(),calls=refreshPreview(e,'different');
  await e._load(true);
  assert.equal(calls.length,1);
  assert.equal(e.regions[0].intent,outline);
  assert.equal(e.regions[0].polygons,clipped);
  assert.equal(e._source.identity,'prior');
  assert.equal(e.dirty,true);
  assert.equal(e._publishable(),false);
  assert.match(e.testStatus.message,/draft retained/i);
});


test('all overlap claimants are distinct options even when unnamed or sharing an Area',()=>{
  const e=editor();
  e.regions.splice(1,0,{id:'dormant',area_id:'living',polygons:[],intent:outline},
    {id:'unnamed',area_id:null,polygons:outline},{id:'also-kitchen',area_id:'kitchen',polygons:outline});
  const involved=e.issues[0];involved.rooms=['some','unnamed','also-kitchen'];
  const picker=e._picker(involved,true);
  assert.deepEqual(picker.children.map(({value})=>value),['','r:some','r:unnamed','r:also-kitchen',':divider','a:unused',':new']);
  assert.deepEqual(picker.children.slice(1,4).map(({label})=>label),
    ['Room 1 · Kitchen','Room 2 · Unassigned (Area needed to publish)','Room 3 · Kitchen']);
  let resolved;
  e._resolve=(id,to)=>{resolved=[id,to];};
  picker.value='r:unnamed';picker.onchange();
  assert.deepEqual(resolved,['issue','r:unnamed']);
  assert.equal(e._roomName(e.regions.at(-1)),'Room 4 · Living');
  e.selected='dormant';assert.equal(e._chosen(),undefined);
});

test('a void still offers the nearby rooms in server order with Area names',()=>{
  const e=editor(),item={...e.issues[0],kind:'void',rooms:['unrelated','some']};
  const picker=e._picker(item,true);
  assert.deepEqual(picker.children.slice(1,3).map(({label})=>label),['Living','Kitchen']);
});

test('map room numbers skip dormant saved outlines',()=>{
  const e=editor();e.points=[];
  e.regions.splice(1,0,{id:'dormant',area_id:'living',polygons:[],intent:outline});
  const groups=new Map(['footprint','regions','issues','surface','sketch'].map(id=>[id,new FakeElement('g')]));
  e.q=id=>groups.get(id);e._draw();
  assert.deepEqual(groups.get('regions').children.filter(n=>n.tag==='text').map(n=>n.textContent),['1','2']);
  assert.equal(groups.get('issues').children[0].attributes['pointer-events'],'fill');
});


test('surface search highlights the current seam and previews the fit without changing the draft',async()=>{
  const e=editor();
  e.points=[];e.canPublish=true;e.issues=[];e._source.surfaceId='scan';
  const current=[{x:5,y:0},{x:5,y:10}],line=[{x:5,y:0},{x:6,y:5},{x:5,y:10}];
  const hint={id:'fit',rooms:['some','unrelated'],current,line},calls=[];
  e._hass={callWS:async msg=>{calls.push(msg);return {suggestions:[hint]};}};
  const groups=new Map(['footprint','regions','issues','surface','sketch','changetitle','changetext',
    'decisionlabel','change'].map(id=>[id,new FakeElement('g')]));
  groups.get('change').querySelector=()=>({focus:()=>{}});
  e.q=id=>groups.get(id);e._render=()=>e._draw();e._setStatus=()=>{};
  const old=e.regions;
  await e._findSurface();
  assert.equal(calls[0].action,'surface_find');assert.equal(calls[0].surface_id,'scan');
  assert.equal(groups.get('surface').children[0].dataset.surface,'fit');
  assert.equal(e.pending,undefined);
  e._offerSurface(hint);
  assert.equal(e.regions,old);assert.equal(calls.length,1);
  assert.equal(e._publishable(),false);
  assert.equal(groups.get('surface').children[0].attributes.points,'5,0 5,10');
  assert.equal(groups.get('surface').children.at(-1).attributes.points,'5,0 6,5 5,10');
  let apply;
  e._update=(regions,plans,args,selected)=>{apply={regions,plans,args,selected};};
  await e._applyChange();
  assert.equal(apply.regions,old);assert.equal(apply.args.action,'surface_apply');
  assert.equal(apply.args.surface_id,'scan');assert.equal(apply.args.surface_hint,'fit');
  assert.equal(apply.selected,'some');
});

function surfaceEditor(){
  const e=editor(),calls=[],elements=new Map();
  e.points=[];e.canPublish=true;e.issues=[];e._source.surfaceId='scan';
  e.q=id=>{
    if(!elements.has(id))elements.set(id,Object.assign(new FakeElement(id),{querySelector:()=>({focus:()=>{}})}));
    return elements.get(id);
  };
  e._point=event=>event.point;e._render=()=>{};e._setStatus=()=>{};
  const current=[{x:5,y:0},{x:5,y:10}],edge=[{x:4,y:1},{x:4,y:9}];
  const base={target:'edge-key',rooms:['some','unrelated'],current,edge};
  e._call=async (_cmd,_regions,_new,msg)=>{
    calls.push(msg);
    return {suggestions:msg.surface_shape?[
      {...base,id:'refit',line:[{x:4,y:0},{x:7,y:3},{x:6,y:8},{x:4,y:10}],shape:msg.surface_shape}
    ]:[{...base,...(!msg.surface_manual&&{id:'auto-fit',line:edge,shape:'straight'})}]};
  };
  return {e,calls};
}

test('map pick and explicit corner count are replayed on apply; stale preview does not apply',async()=>{
  const {e,calls}=surfaceEditor();
  e._beginSurface(false);
  assert.equal(e.mode,'surface-pick');
  e._mapClick({point:{x:4,y:5}});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(e.mode,null);
  e._offerSurface(e.surfaceHints[0]);
  e.q('surfaceshape').value='angled';e.q('surfacecorners').value='2';e._surfaceOptions();
  const applied=[];e._update=(regions,plans,args)=>applied.push(args);
  await e._applyChange();assert.equal(applied.length,0);
  await e._refitSurface();
  assert.equal(calls[1].surface_target,'edge-key');assert.equal(calls[1].surface_corners,2);
  assert.equal(e.pending.hint.line.length,4);
  await e._applyChange();
  assert.equal(JSON.stringify(applied[0]),JSON.stringify({...calls[1],action:'surface_apply',surface_hint:'refit'}));
});

test('no-mask manual alignment collects endpoints and requests a preview before applying',async()=>{
  const {e,calls}=surfaceEditor();e._source.surfaceId=null;
  e._beginSurface(true);
  assert.equal(e.mode,'surface-seam');
  e._mapClick({point:{x:5,y:5}});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(calls[0].surface_manual,true);assert.equal(calls[0].surface_id,undefined);
  e._offerSurface(e.surfaceHints[0]);assert.equal(e.pending.shape,'straight');
  await e._refitSurface();assert.equal(calls.length,1);
  e._mapClick({point:{x:4,y:0}});e._mapClick({point:{x:4,y:10}});
  await e._refitSurface();assert.equal(calls.length,2);
  assert.equal(JSON.stringify(calls[1].points),'[[4,0],[4,10]]');
  assert.equal(calls[1].surface_shape,'straight');
  assert.equal(e.pending.ready,true);
});

test('native outline preview follows selection and refuses a stale frame or saved revision',()=>{
  const e=editor(),pick={value:'7'},panel={open:true};
  e.q=id=>({'native-links':panel,'native-pick':pick}[id]);
  e._data={signature:'current',layout:{revision:4}};
  const segment={id:7,polygons:outline,outline_key:'readback'};
  e._native={signature:'current',footprint:'token',revision:4,segments:[segment]};
  assert.equal(e._nativeOutline(),segment);
  e._data.layout.revision++;
  assert.equal(e._nativeOutline(),null);
  e._data.layout.revision--;
  e._source.identity='different';
  assert.equal(e._nativeOutline(),null);
  e._source.identity='token';
  panel.open=false;
  assert.equal(e._nativeOutline(),null);
});

test('robot link inventory can be inspected against a stale layout without publishing it',async()=>{
  const e=editor(),sent=[];
  e.stale=true;e._render=()=>{};e._setStatus=()=>{};
  const data={publication:'map_changed',links:[],segments:[]};
  e._hass={callWS:async msg=>{sent.push(msg.type);return data;}};
  await e._inspectNative();
  assert.deepEqual(sent,['vacuum_manager/room_layout/native_links']);
  assert.equal(e._native,data);
  assert.equal(e.stale,true);
});


function divisionEditor(){
  const e=editor(),nodes=new Map();
  e.canPublish=true;e._data={signature:'frame',layout:{revision:4}};
  e.q=id=>{
    if(!nodes.has(id))nodes.set(id,new FakeElement('div'));
    return nodes.get(id);
  };
  for(const id of ['division-pick','native-step','native-block','native-pick'])e.q(id).value='';
  e.q('native-links').open=true;
  return e;
}

const patchChoice={id:'test-key',from_name:'Hallway',to_name:'Living Room',patch:clipped,
  drawn:[[{x:4,y:0},{x:4,y:6}]],robot:[[{x:6,y:0},{x:6,y:6}]]};

test('division preview compares a complete draft via a non-publishing action',async()=>{
  const e=divisionEditor(),sent=[];e._render=()=>{};e._setStatus=()=>{};
  const data={suggestions:[patchChoice],boundary_plan:{steps:[],blockers:[]}};
  e._hass={callWS:async msg=>{sent.push(msg);return data;}};
  await e._inspectNative(true);
  assert.equal(sent.length,1);
  assert.equal(sent[0].type,'vacuum_manager/room_layout/draft');
  assert.equal(sent[0].action,'division_review');
  assert.equal(sent[0].signature,'frame');
  assert.equal(sent[0].revision,4);
  assert.equal(e.dirty,true);
  assert.equal(e._currentDivision(),data);
  e.canPublish=false;
  await e._inspectNative(true);
  assert.equal(sent.length,1);
});

test('both divider overlays and projected steps are bound to the reviewed draft and map',()=>{
  const e=divisionEditor(),step={kind:'split',lines:[]};e.points=[];
  e._division={binding:{regions:e.regions,plans:e.newRooms,signature:'frame',revision:4,footprint:'token'},
    data:{suggestions:[patchChoice],boundary_plan:{steps:[step],blockers:[]}}};
  e.q('native-step').value='0';
  assert.equal(e._nativePlanStep(),step);
  e.q('division-pick').value=patchChoice.id;e._showNativeLayer('division-pick');
  assert.equal(e._nativePlanStep(),null);
  e._draw();
  const [patch,drawn,robot]=e.q('sketch').children;
  assert.equal(patch.attributes['fill'],'#ee853b');assert.equal(patch.attributes['stroke'],'none');
  assert.equal(drawn.attributes['stroke'],'white');assert.ok(drawn.attributes['stroke-dasharray']);
  assert.equal(robot.attributes['stroke'],'#ff79da');
  e.regions=[...e.regions];
  assert.equal(e._currentDivision(),null);
  e.regions=e._division.binding.regions;
  e._data.layout.revision=5;
  assert.equal(e._currentDivision(),null);
});

test('Keep performs no update; Use applies one undoable draft action and recalculates',async()=>{
  const e=divisionEditor(),sent=[];e._render=()=>{};e._setStatus=()=>{};e._cancel=()=>{};e.undo=[];
  const divided={suggestions:[patchChoice],boundary_plan:{steps:[],blockers:[]}};
  const changed=e.regions.map(r=>({...r}));
  e._hass={callWS:async msg=>{
    sent.push(msg);
    if(msg.action==='division_apply')return {regions:changed,issues:[],can_publish:true};
    return sent.length===3?{...divided,suggestions:[]}:divided;
  }};
  await e._reviewDivisions();
  e.q('division-pick').value=patchChoice.id;
  const prior=e.regions;e._keepDivision();
  assert.equal(e.regions,prior);assert.equal(sent.length,1);assert.equal(e.undo.length,0);
  e._keptDivisions.clear();e.q('division-pick').value=patchChoice.id;
  await e._applyDivision();
  assert.deepEqual(sent.map(m=>m.action),['division_review','division_apply','division_review']);
  assert.equal(sent[1].division_choice,patchChoice.id);
  assert.ok(sent.every(m=>m.type==='vacuum_manager/room_layout/draft'));
  assert.equal(e.undo[0].regions,prior);
  assert.equal(e.regions,changed);
  assert.equal(e._currentDivision().suggestions.length,0);
});

test('native plan shows overlap, protected rooms, and a concrete blocked grid cell',()=>{
  const e=editor();e.dirty=false;
  const nodes=new Map();
  e.q=id=>{if(!nodes.has(id))nodes.set(id,new FakeElement(id==='native-block'||id==='native-step'?'select':'div'));return nodes.get(id);};
  const plan={robot_count:2,target_count:3,projected_count:2,status:'blocked',steps:[],unplanned:['Dining','Kitchen'],
    inventory:[{segment:'1',areas:['Bedroom'],protected:true},{segment:'3',areas:['Dining','Kitchen'],protected:false}],
    blockers:[{segment:'3',areas:['Dining','Kitchen'],checks:[{reason:'grid_changed',count:1,cell:{row:4,column:7}}]}]};
  e._renderNativePlan({boundary_plan:plan},false);
  assert.match(e.q('native-plan-inventory').children[0].textContent,/Bedroom.*protected/);
  assert.match(e.q('native-plan-blockers').children[0].textContent,/segment 3.*Dining, Kitchen.*grid column 7, row 4/);
  assert.match(e.q('native-plan-summary').textContent,/No edits sent/);
  e._renderNativePlan(null,true);
  assert.equal(e.q('native-plan').hidden,true);
});

function draftEditor() {
  const e=editor(),nodes=new Map(),calls=[];
  Object.assign(e,{_robotWorkspace:true,_data:{signature:'frame',revision:0},_size:[12,10],
    _source:{identity:'footprint',outline,unresolved:0,surfaceId:'scan'},regions:[],issues:[],points:[],undo:[],dirty:false});
  e.q=id=>{
    if(!nodes.has(id))nodes.set(id,Object.assign(new FakeElement(id),{
      toggleAttribute(key,on){this[key]=on;},focus(){},querySelector(){return this.image??=new FakeElement('image');},
    }));
    return nodes.get(id);
  };
  const seed=[{id:'robot-1',area_id:null,polygons:outline},{id:'robot-2',area_id:null,polygons:clipped}];
  const a={id:'robot-1',area_id:null,polygons:clipped},b={id:'zone-3',area_id:null,polygons:outline};
  const choices=[{id:'drawn',lines:[[{x:2,y:0},{x:4,y:6}]],changes:[a,b]},
    {id:'robot',lines:[[{x:2,y:0},{x:2,y:6}]],changes:[{...a,polygons:outline},b]}];
  let saved=null;
  e._hass={user:{is_admin:true},callWS:async msg=>{
    calls.push(msg);
    if(msg.action==='get')return {build_id:e.testBuild,signature:'frame',revision:saved?1:0,regions:saved||[],
      source:{image:'QQ==',size:[12,10],identity:'footprint',unresolved:0,surface_id:'scan',outline}};
    if(msg.action==='start')return {regions:seed};
    if(msg.action==='divide')return {choices};
    if(msg.action==='merge')return {choices:[{id:'merge',lines:[],changes:[seed[0]]}]};
    if(msg.action==='save'){saved=msg.regions;return {revision:1,regions:saved};}
    throw new Error(`unexpected action: ${msg.action}`);
  }};
  e._point=event=>event.point;
  return {e,calls,seed,choices};
}

test('robot draft is separate, preview requires explicit choice, undo restores and save reopens geometry only',async()=>{
  const {e,calls,seed,choices}=draftEditor();
  await e._load();
  assert.equal(e.q('published-top').hidden,true);
  assert.equal(e.q('published-bottom').hidden,true);
  assert.equal(e.q('robot-top').hidden,false);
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
  assert.equal(calls.at(-1).surface_id,'scan');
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
  await e._load();
  assert.equal(e.regions,seed);
  assert.equal(e.dirty,false);
  assert.equal(e._data.revision,1);
  assert.ok(calls.every(c=>c.type.endsWith('/robot_draft')&&!('new_rooms' in c)&&!('sync_native' in c)));
});

test('merge does not apply on selection and cancellation leaves both zones unchanged',async()=>{
  const {e,calls,seed}=draftEditor();
  await e._load();await e._startRobotDraft();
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
  await e._load();await e._startRobotDraft();
  e._hass.callWS=async()=>({build_id:e.testBuild,signature:'frame',revision:0,regions:[],
    source:{image:'QQ==',size:[12,10],identity:'changed',unresolved:0,outline}});
  await e._loadRobot(true);
  assert.equal(e.regions,seed);
  assert.equal(e._source.identity,'footprint');
  assert.equal(e.q('robot-save').disabled,true);
  assert.match(e.q('status').textContent,/Draft kept in this tab/);
});
