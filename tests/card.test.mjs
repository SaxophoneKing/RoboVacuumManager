import {test} from 'node:test';
import assert from 'node:assert/strict';
import {chooseCalibration,zoneFromPixels,transportFor} from '../frontend/geometry.mjs';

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
  card._toRobot=chooseCalibration(pairs,[]).toRobot; card._zones=[[200,300,500,700]];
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
