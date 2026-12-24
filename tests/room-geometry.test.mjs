import {test} from 'node:test';
import assert from 'node:assert/strict';
import {roomOutline, snapRoomBoundary, divideRoom, mergeRooms, roomLabelPoint} from '../frontend/room-geometry.mjs';
const p=(x,y)=>({x,y});
const room=(...pairs)=>roomOutline(pairs.map(([x,y])=>p(x,y)));
const area=points=>points.reduce((sum,a,i)=>{const b=points[(i+1)%points.length];return sum+a.x*b.y-b.x*a.y;},0)/2;
const rect=room([0,0],[100,0],[100,100],[0,100]);

test('snap near the middle of a boundary edge and reject a far-away point',()=>{
  assert.deepEqual(snapRoomBoundary(rect,p(40,3),4),p(40,0));
  assert.equal(snapRoomBoundary(rect,p(40,5),4),null);
});
test('a bent division creates two non-rectangular shapes and merges back precisely',()=>{
  const parts=divideRoom(rect,[p(0,60),p(40,60),p(40,35),p(100,35)]);
  assert.ok(parts.every(x=>x.length>4));
  assert.equal(parts.reduce((n,points)=>n+area(points),0),10000);
  const merged=mergeRooms(...parts);
  assert.equal(merged.length,4);assert.equal(area(merged),10000);
});
test('partial shared edges merge correctly when correcting a misplaced division',()=>{
  const a=room([0,0],[40,0],[40,100],[0,100]);
  const b=room([40,0],[60,0],[60,50],[40,50]);
  const combined=mergeRooms(a,b);
  assert.equal(combined.length,6);assert.equal(area(combined),5000);
  assert.throws(()=>mergeRooms(a,room([40,100],[60,100],[60,120],[40,120])),/share a boundary/);
});
test('non-axis-aligned edges can be snapped, divided, and restored',()=>{
  const triangle=room([10,10],[110,90],[10,100]);
  const a=snapRoomBoundary(triangle,p(61,49),5),b=snapRoomBoundary(triangle,p(17,89),9);
  assert.ok(a && b);
  const parts=divideRoom(triangle,[a,b]);
  assert.ok(Math.abs(area(mergeRooms(...parts))-area(triangle))<1e-6);
});
test('invalid trace or cut never becomes a room',()=>{
  assert.throws(()=>room([0,0],[30,40],[0,35],[40,0]),/cross|enclose/);
  assert.throws(()=>room([0,0],[70,0],[30,0],[30,50],[0,50]),/double back|cross/);
  assert.throws(()=>divideRoom(rect,[p(0,10),p(130,50),p(90,100)]),/inside/);
  const concave=room([0,0],[100,0],[100,30],[30,30],[30,100],[0,100]);
  assert.throws(()=>divideRoom(concave,[p(100,20),p(20,100)]),/inside|boundary/);
  const label=roomLabelPoint(concave);assert.ok(label.x<30||label.y<30);
});
