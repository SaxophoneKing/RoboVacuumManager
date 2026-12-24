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
  });
  const e=Object.create(element.prototype);
  Object.assign(e,{
    _size:[12,10],_source:{identity:'token',outline:[]},dirty:true,newRooms:[],
    regions:[{id:'some',area_id:'kitchen'},{id:'unrelated',area_id:'living'}],
    issues:[{id:'issue',kind:'overlap',number:1,rooms:['some'],areas:['unused'],polygons:[[[{x:0,y:0},{x:6,y:0},{x:0,y:6}]]]}],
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
