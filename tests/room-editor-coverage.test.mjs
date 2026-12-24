import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {test} from 'node:test';

class FakeElement {
  constructor(tag){this.tag=tag;this.children=[];this.attributes={};this.dataset={};}
  setAttribute(key,value){this.attributes[key]=String(value);}
  append(...args){this.children.push(...args);}
  replaceChildren(){this.children=[];}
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
    _size:[12,10],_source:{identity:'token',outline:[]},dirty:true,newRooms:[],
    regions:[{id:'some',area_id:'kitchen'},{id:'unrelated',area_id:'living'}],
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
  assert.ok(!select.children.some(option=>option.label==='Living'));
});

test('map issue path has the exact same ID and label as its assignment row',()=>{
  const e=editor();e.regions=[];e.selected='issue';e.points=[];
  const groups=new Map(['footprint','regions','issues','sketch'].map(id=>[id,new FakeElement('g')]));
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
