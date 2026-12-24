import {test} from 'node:test';
import assert from 'node:assert/strict';
import {chooseCalibration,zoneFromPixels,transportFor,transportAllowed,zoneEdgePadding,validZone,addZoneInView,dragZone,corners} from '../frontend/geometry.mjs';

const pairs=[[10,20],[90,20],[10,80]].map(([x,y])=>({map:{x,y},vacuum:{x:x*10,y:1000-y*10}}));

test('inherit transform metadata, allow local fallback, require calibration when neither is valid',()=>{
  const fit=chooseCalibration(pairs,pairs);
  assert.equal(fit.source,'map metadata');
  assert.deepEqual(fit.toRobot({x:50,y:50}),{x:500,y:500});
  assert.equal(chooseCalibration([null,null,null],pairs).source,'local settings');
  assert.equal(chooseCalibration([],undefined).toRobot,null);
  assert.deepEqual(zoneFromPixels({x:20,y:30},{x:50,y:70},fit.toRobot,fit.toMap,{w:100,h:100}),[200,300,500,700]);
});

test('transport replaces Play in the same action group',()=>{
  assert.deepEqual(transportFor('docked'),['play']);
  assert.deepEqual(transportFor('cleaning'),['pause','stop','return_to_base']);
  assert.deepEqual(transportFor('paused'),['resume','stop','return_to_base']);
  assert.deepEqual(transportFor('idle'),['play','return_to_base']);
  assert.deepEqual(transportFor('returning'),['stop','return_to_base']);
  assert.deepEqual(transportFor('unavailable'),['return_to_base']);
  assert.equal(transportAllowed('idle','return_to_base'),true);
  for(const state of ['docked','returning','unavailable','unknown'])assert.equal(transportAllowed(state,'return_to_base'),false);
  assert.equal(transportAllowed('returning','stop'),true);
});

let Card;
globalThis.HTMLElement=class {};
globalThis.window={confirm:()=>true};
globalThis.customElements={get:()=>undefined,define:(_name,klass)=>{Card=klass;}};
await import('../frontend/card.mjs');

function fixture({preview=true, canControl=true, active='Fixture floor', state='docked'}={}) {
  const card=Object.create(Card.prototype);
  const entity='vacuum.synthetic', map='image.synthetic';
  card._info={version:'__VM_VERSION__',build_id:'__VM_BUILD_ID__',entity,map_entity:map,map_count:1,
    can_control:canControl, entities:{active_map:'select.synthetic_floor'}, settings:{preview_only:preview,expected_size:[100,100],expected_map:'Fixture floor',single_map:false}};
  card._config={}; card._size={w:100,h:100}; card._overrides={}; card._repeats=1;
  const fit=chooseCalibration(pairs,[]);
  card._toRobot=fit.toRobot;card._toMap=fit.toMap;card._view={x:0,y:0,w:100,h:100};card._zones=[[200,300,500,700]];
  card._render=()=>undefined; card._q=()=>({});card._waitState=()=>undefined;
  const calls=[];
  card._hass={connected:true,states:{[entity]:{state,attributes:{fan_speed_list:['balanced']}},'select.synthetic_floor':{state:active}},
    services:{vacuum:{send_command:{},pause:{},stop:{},return_to_base:{},set_fan_speed:{}}},
    callWS:async ()=>card._info, callService:async (...args)=>{calls.push(args);}};
  return {card,calls};
}

test('default preview and read-only access do not perform writes',async ()=>{
  for(const options of [{},{preview:false,canControl:false}]){
    const {card,calls}=fixture(options);card._overrides={fan_speed:'balanced'};
    await card._clean();await card._transport('locate');
    assert.equal(calls.length,0);assert.equal(JSON.parse(card._preview).preview_only,true);
  }
});

test('eligible live zone uses resolved device and sends precisely one zone command',async ()=>{
  const {card,calls}=fixture({preview:false});await card._clean();
  assert.deepEqual(calls,[['vacuum','send_command',{command:'app_zoned_clean',params:[[200,300,500,700,1]]},{entity_id:'vacuum.synthetic'}]]);
});

test('missing calibration, wrong map, hidden map, or a changed setting blocks writes',async ()=>{
  for(const kind of ['missing_calibration','map_switch','map_hidden','preview_turned_on','entity_changed']){
    const {card,calls}=fixture({preview:false,active:kind==='map_switch'?'Other floor':'Fixture floor'});
    if(kind==='missing_calibration')card._toRobot=null;
    if(kind==='map_hidden')card._info.active_map_unreadable=true;
    if(kind==='preview_turned_on')card._hass.callWS=async ()=>({...card._info,settings:{...card._info.settings,preview_only:true}});
    if(kind==='entity_changed')card._hass.callWS=async ()=>({...card._info,entity:'vacuum.other'});
    await card._clean();assert.deepEqual(calls,[],kind);
  }
});

test('zone resume never uses generic vacuum.start',async ()=>{
  const {card,calls}=fixture({preview:false,state:'paused'});
  await card._transport('resume');assert.equal(calls.length,0);
  card._ownedZone=true;await card._transport('resume');
  assert.equal(calls[0][2].command,'resume_zoned_clean');
});

const mapSize={w:100,h:100};
const {toMap,toRobot}=chooseCalibration(pairs,[]);

test('zones may overshoot the image by the bounded margin but must overlap it',()=>{
  assert.equal(zoneEdgePadding(mapSize),10);
  assert.equal(validZone([-100,200,200,500],toMap,mapSize),true);
  assert.equal(validZone([-101,200,200,500],toMap,mapSize),false);
  assert.equal(validZone([-100,200,0,500],toMap,mapSize),false);
  assert.equal(validZone([200,200,249,500],toMap,mapSize),false);
  const skew=({x,y})=>({x:(x-y)/25,y:(x+y)/25});
  // The polygon's bounding box intersects the top-left corner, but the box itself does not.
  const outside=[-140,-90,-70,90], projected=corners(outside).map(skew);
  assert.ok(projected.some(p=>p.x>0)&&projected.some(p=>p.y>0));
  assert.ok(projected.every(p=>p.x>=-10&&p.y>=-10));
  assert.equal(validZone(outside,skew,mapSize),false);
});

test('adding places a zone in the current viewport and staggers later zones',()=>{
  const view={x:50,y:35,w:25,h:25};
  const first=addZoneInView(view,0,toRobot,toMap,mapSize);
  const center=toMap({x:(first[0]+first[2])/2,y:(first[1]+first[3])/2});
  assert.ok(Math.hypot(center.x-62.5,center.y-47.5)<0.1); // integer robot-unit rounding
  assert.notDeepEqual(first,addZoneInView(view,1,toRobot,toMap,mapSize));
  for(const p of corners(first).map(toMap))assert.ok(p.x>=view.x&&p.x<=view.x+view.w&&p.y>=view.y&&p.y<=view.y+view.h);
});

test('moving and resizing keeps the exact robot rectangle within the permitted envelope',()=>{
  const zone=[100,300,400,600];
  assert.deepEqual(dragZone(zone,{x:-150,y:0},null,toMap,mapSize),[-50,300,250,600]);
  assert.deepEqual(dragZone(zone,{x:-6000,y:0},null,toMap,mapSize),[-100,300,200,600]);
  assert.deepEqual(dragZone(zone,{x:50,y:-50},0,toMap,mapSize),[150,250,400,600]);
  assert.deepEqual(dragZone(zone,{x:50,y:-50},1,toMap,mapSize),[100,250,450,600]);
  assert.deepEqual(dragZone(zone,{x:50,y:50},2,toMap,mapSize),[100,300,450,650]);
  assert.deepEqual(dragZone(zone,{x:-50,y:50},3,toMap,mapSize),[50,300,400,650]);
  assert.deepEqual(dragZone(zone,{x:999,y:999},0,toMap,mapSize),[350,550,400,600]);
});

test('zone tool flow: empty drag does nothing; add, move, resize and preview do not write',async()=>{
  const {card,calls}=fixture();card._zones=[];
  card._map={setPointerCapture:()=>{}};card._draw=()=>{};
  card._point=e=>({x:e.clientX,y:e.clientY});
  const event=(x,y,zone,corner)=>({clientX:x,clientY:y,button:0,isPrimary:true,pointerId:1,preventDefault(){},
    target:{closest:()=>zone===undefined?null:{dataset:{zone,corner}}}});
  card._pointerDown(event(15,15));card._pointerUp(event(20,20));assert.equal(card._zones.length,0);
  card._addZone();card._addZone();assert.equal(card._selectedZone,1);
  card._pointerDown(event(50,50,'0'));card._pointerMove(event(10,50));
  assert.equal(card._zones[0][0],330); // committed rectangle is unchanged until pointer-up
  card._pointerUp(event(10,50));assert.equal(card._zones[0][0],-70);
  card._pointerDown(event(27,67,'0','1'));card._pointerUp(event(32,67));
  assert.deepEqual(card._zones[0],[-70,330,320,670]);
  await card._clean();
  assert.deepEqual(JSON.parse(card._preview).data.params,card._zones.map(zone=>[...zone,1]));
  assert.deepEqual(calls,[]);
});

test('Stop then Idle still permits Return to Dock; duplicate or unauthorized docking does not dispatch',async()=>{
  const {card,calls}=fixture({preview:false,state:'cleaning'});
  await card._transport('stop');
  card._hass.states[card._entity].state='idle';
  await card._transport('return_to_base');
  for(const state of ['returning','docked','unavailable']){
    card._hass.states[card._entity].state=state;await card._transport('return_to_base');
  }
  card._hass.states[card._entity].state='idle';card._config.dry_run=true;
  await card._transport('return_to_base');
  assert.deepEqual(calls.map(call=>call[1]),['stop','return_to_base']);
});


test('the zone polygon and all four handles use the exact rectangle in the preview payload',async()=>{
  const {card}=fixture();
  function element(name){return {name,attrs:{},dataset:{},children:[],
    setAttribute(k,v){this.attrs[k]=String(v);},append(...children){this.children.push(...children);},replaceChildren(){this.children=[];}};}
  globalThis.document={createElementNS:(_ns,name)=>element(name)};
  try{
    card._overlay=element('g');card._map={getScreenCTM:()=>({a:1})};
    card._zones=[[-50,300,250,600]];card._draw();await card._clean();
    const {params:[row]}=JSON.parse(card._preview).data;
    const points=corners(row).map(card._toMap);
    const [polygon]=card._overlay.children;
    assert.equal(polygon.attrs.points,points.map(p=>`${p.x},${p.y}`).join(' '));
    const handles=card._overlay.children.filter(el=>el.attrs.class==='zone-handle');
    assert.equal(handles.length,4);
    assert.deepEqual(handles.map(el=>({x:Number(el.attrs.cx),y:Number(el.attrs.cy)})),points);
  }finally{delete globalThis.document;}
});
