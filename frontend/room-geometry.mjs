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
export function roomOutline(points){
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
export function snapRoomBoundary(points,p,threshold){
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
export function divideRoom(outline,line){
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
export function mergeRooms(a,b){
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

export function roomLabelPoint(p){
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
