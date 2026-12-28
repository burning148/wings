import * as T from "three";

// 使用月光版的羽毛和五官作为共同表面，日光只改变亮度、色温和轮廓光。
const plumage=`
  vec3 sunlight(vec3 c,float x){
    float side=smoothstep(465.,820.,x);
    float rim=smoothstep(.01,.29,c.b-.32*c.r)*smoothstep(.04,.24,c.b);
    vec3 warm=c*mix(vec3(1.01,.98,.99),vec3(1.23,1.18,1.06),side);
    warm+=vec3(.075,.035,.014)*side*sqrt(c.r);
    vec3 gold=vec3(.88,.33,.08)*(.57+.36*c.b)+vec3(.22,.31,.27)*c.g;
    return mix(warm,gold,rim);
  }
  vec3 surface(vec2 uv,vec3 day,sampler2D art,float night){
    vec3 moon=texture2D(art,uv).rgb;
    vec2 p=vec2(uv.x,1.-uv.y)*vec2(1672.,941.);
    float leftBound=178.+51.*(1.-smoothstep(256.,319.,p.y))+135.*smoothstep(393.,590.,p.y);
    float region=smoothstep(leftBound,leftBound+15.,p.x)*(1.-smoothstep(824.,855.,p.x))
                *(1.-smoothstep(725.,792.,p.y));
    float face=1.-smoothstep(.87,1.,length((p-vec2(545.,320.))/vec2(230.,172.)));
    float eyeGuard=1.-smoothstep(.85,1.,length((p-vec2(682.,275.))/vec2(73.,83.)));
    face=max(face,eyeGuard);
    float chest=1.-smoothstep(.86,1.,length((p-vec2(539.,599.))/vec2(186.,223.)));
    float around=textureLod(art,uv,4.).r;
    float core=smoothstep(.04,.23,around)*smoothstep(.017,.098,moon.r-moon.b*.4);
    float feather=max(smoothstep(.021,.18,moon.r),smoothstep(.17,.60,moon.b));
    float mask=max(max(face,chest),feather)*region;
    // 用相邻墙面的暖光填补旧轮廓外露的窄边。
    float oldEdge=smoothstep(.09,.24,day.r-day.g)*(1.-smoothstep(.22,.54,day.b));
    vec3 wall=mix(vec3(.86,.65,.49),vec3(1.,.82,.66),smoothstep(180.,760.,p.x));
    vec3 bg=mix(day,wall,oldEdge*region*(1.-smoothstep(660.,732.,p.y)));
    float inside=max(max(face,chest),core);
    float border=(1.-max(face,chest))*(1.-smoothstep(.28,.65,around));
    vec3 fur=sunlight(moon,p.x);
    float cool=smoothstep(.05,.3,moon.b);
    vec3 strand=mix(vec3(.88,.25,.026),vec3(.96,.46,.16),cool);
    fur=mix(fur,strand,border*(1.-smoothstep(.07,.52,moon.r)));
    vec2 eyeDelta=p-(p.x<535.?vec2(470.,355.):vec2(665.,269.));
    float eyes=1.-smoothstep(46.,77.,length(eyeDelta*vec2(.90,1.)));
    vec3 neutral=moon*vec3(1.12,1.05,.94);
    neutral=mix(neutral,vec3(dot(neutral,vec3(.24,.58,.18)))*vec3(1.18,1.,.87),smoothstep(.01,.12,moon.b-moon.r));
    fur=mix(fur,neutral,eyes);
    vec3 lit=mix(bg,fur,max(mask,inside*region));
    // 去除暗底混入羽尖的颜色，用连续覆盖率保留细羽间隙。
    float fringe=(1.-max(face,chest))*region*(1.-smoothstep(.23,.55,around));
    vec3 tipColor=mix(vec3(.89,.26,.035),vec3(1.,.48,.18),cool);
    vec3 tip=mix(tipColor,fur,smoothstep(.25,.68,moon.r));
    float coverage=smoothstep(.006,.37,moon.r+.20*moon.b);
    lit=mix(lit,mix(bg,tip,coverage),fringe);
    // 左侧羽毛在深色底上带有蓝黑色的半透明像素，按羽丝亮度还原透光边缘。
    float back=(1.-smoothstep(475.,550.,p.x))*(1.-smoothstep(490.,554.,p.y));
    float plant=(1.-smoothstep(211.,244.,p.x))*(1.-smoothstep(258.,311.,p.y));
    vec3 sky=mix(bg,wall,1.-smoothstep(.32,.72,day.r));
    // 采样羽丝两侧的低频亮度，区分贴着背景的羽尖和羽毛内部的阴影。
    vec2 stepUV=vec2(10.,10.)/vec2(1672.,941.);
    float outside=min(min(textureLod(art,uv+stepUV,2.).r,textureLod(art,uv-stepUV,2.).r),
                      min(textureLod(art,uv+vec2(stepUV.x,-stepUV.y),2.).r,
                          textureLod(art,uv+vec2(-stepUV.x,stepUV.y),2.).r));
    float edge=1.-smoothstep(.018,.16,outside);
    float outline=back*(1.-max(face,chest))*region*(1.-plant);
    // 边缘只用原羽纹确定覆盖率，避免把夜景暗底当作羽毛颜色带入日景。
    float fibers=smoothstep(.025,.78,sqrt(moon.r));
    vec3 fine=mix(vec3(.96,.37,.085),vec3(.93,.225,.02),fibers);
    vec3 warmTip=mix(fine,fur,smoothstep(.28,.79,moon.r));
    float depth=smoothstep(.16,.38,around)*smoothstep(.006,.07,moon.r);
    vec3 hairColor=mix(mix(sky,vec3(.78,.225,.04),depth),warmTip,fibers);
    lit=mix(lit,hairColor,outline*edge);
    // 右侧脸颊沿用日光原画的渐变和细羽，避开眼眶和喙。
    float cheek=smoothstep(702.,752.,p.x)*(1.-smoothstep(425.,494.,p.y));
    float forehead=smoothstep(528.,605.,p.x)*(1.-smoothstep(114.,222.,p.y));
    float flank=smoothstep(651.,739.,p.x)*smoothstep(451.,514.,p.y);
    lit=mix(lit,day,max(flank,max(cheek,forehead))*(1.-eyes));
    return mix(lit,moon,night);
  }
`;

// 横截面从肩胛延伸到翼尖。根部深入胸口，始终由躯干骨控制。
const left = [
  [492,501,520,530],[417,522,525,581],[363,556,510,638],
  [326,596,483,684],[285,647,465,715],[265,702,409,756],
  [273,751,359,785],[301,780,311,782],
];
const right = [
  [636,479,633,495],[697,444,712,577],[760,398,782,641],
  [795,327,845,613],[843,248,911,571],[899,244,962,487],
  [956,272,990,396],[981,344,980,350],
];

// 和展开时相同的八个截面，收拢时外缘沿肩膀向下，内缘埋入胸羽。
const folded=[
  [699,458,661,473],[770,489,672,516],[806,538,674,574],
  [833,597,683,632],[839,662,691,693],[817,723,693,755],
  [797,777,717,798],[758,806,751,806],
];
const foldAngle=1.93;

function positive(x:number){
  const t=T.MathUtils.clamp(x/.16,0,1);
  return x*t*(2-t);
}

function wing(day:T.Texture, night:T.Texture, isLeft:boolean, side:T.Texture, moon:T.Texture) {
  const guide=isLeft?left:right;
  const x=isLeft?433:709, y=isLeft?566:482;
  const edges=[0,2].map(i=>new T.CatmullRomCurve3(
    guide.map(row=>new T.Vector3(row[i]-x,y-row[i+1],0)),
  ));
  const closedEdges=[0,2].map(i=>new T.CatmullRomCurve3(
    folded.map(row=>new T.Vector3(row[i]-x,y-row[i+1],0)),
  ));
  const geometry=new T.BufferGeometry();
  const tucked:number[]=[], sideUV:number[]=[];
  const axis=new T.Vector3(0,0,1);
  const pos:number[]=[], uv:number[]=[], index:number[]=[];
  const weights:number[]=[], joints:number[]=[], fades:number[]=[];
  const rings=96, steps=56;
  for(let j=0;j<=rings;j++){
    const t=j/rings;
    const [a,b]=edges.map(curve=>curve.getPoint(t));
    const [outer,inner]=closedEdges.map(curve=>curve.getPoint(t));
    const arm=T.MathUtils.smoothstep(t,0,isLeft?.22:.13);
    const wrist=T.MathUtils.smoothstep(t,.25,.68);
    const tip=T.MathUtils.smoothstep(t,.56,.96);
    for(let i=0;i<=steps;i++){
      const angle=Math.PI*i/steps;
      const p=a.clone().lerp(b,.5-.5*Math.cos(angle));
      const z=Math.sin(angle)*Math.pow(Math.sin(Math.PI*t),.6)*63;
      // 在肩骨局部空间收束飞羽，再交给同一副骨架旋转，翼尖始终沿圆弧运动。
      const q=outer.clone().lerp(inner,.5-.5*Math.cos(angle));
      sideUV.push((x+q.x)/1672,1-(y-q.y)/941);
      q.applyAxisAngle(axis,foldAngle);
      tucked.push(q.x,q.y,z*.72);
      pos.push(p.x,p.y,z);
      uv.push((x+p.x)/1672,1-(y-p.y)/941);
      joints.push(0,1,2,3);
      weights.push(1-arm,arm-wrist,wrist-tip,tip);
      fades.push(T.MathUtils.smoothstep(t,.04,isLeft?.28:.19)*T.MathUtils.smoothstep(Math.sin(angle),0,.53));
      if(i&&j){
        const k=j*(steps+1)+i;
        index.push(k-steps-2,k-steps-1,k,k-steps-2,k,k-1);
      }
    }
  }
  geometry.setAttribute("position",new T.Float32BufferAttribute(pos,3));
  geometry.setAttribute("uv",new T.Float32BufferAttribute(uv,2));
  geometry.setAttribute("skinIndex",new T.Uint16BufferAttribute(joints,4));
  geometry.setAttribute("skinWeight",new T.Float32BufferAttribute(weights,4));
  geometry.setAttribute("coverage",new T.Float32BufferAttribute(fades,1));
  geometry.setAttribute("tucked",new T.Float32BufferAttribute(tucked,3));
  geometry.setAttribute("sideUV",new T.Float32BufferAttribute(sideUV,2));
  geometry.setIndex(index);
  geometry.computeVertexNormals();
  const material=new T.ShaderMaterial({
    transparent:true, side:T.DoubleSide, depthWrite:true,
    uniforms:{sideArt:{value:moon},sideKey:{value:side},art:{value:night},day:{value:day},light:{value:0},left:{value:Number(isLeft)},fold:{value:0}},
    vertexShader:`
      #include <common>
      #include <skinning_pars_vertex>
      attribute float coverage;
      attribute vec3 tucked;
      attribute vec2 sideUV;
      uniform float fold;
      varying vec2 foldedUV;
      varying float opacity;
      varying vec2 coord;
      void main(){
        coord=uv;
        foldedUV=sideUV;
        opacity=coverage;
        #include <skinbase_vertex>
        #include <begin_vertex>
        transformed=mix(transformed,tucked,fold);
        #include <skinning_vertex>
        gl_Position=projectionMatrix*modelViewMatrix*vec4(transformed,1.);
      }`,
    fragmentShader:`
      ${plumage}
      varying float opacity;
      varying vec2 coord;
      varying vec2 foldedUV;
      uniform sampler2D art,day,sideArt,sideKey;
      uniform float left,fold,light;
      void main(){
        vec3 key=texture2D(day,coord).rgb;
        vec3 pigment=texture2D(art,coord).rgb;
        vec3 c=mix(sunlight(pigment,coord.x*1672.),pigment,light);
        vec2 p=vec2(coord.x,1.-coord.y)*vec2(1672.,941.);
        float a=opacity*(1.-smoothstep(.21,.44,key.b));
        if(left>.5){
          a*=smoothstep(508.,557.,p.y);
          a*=smoothstep(493.,560.,p.y-.14*(p.x-398.));
          a*=1.-smoothstep(462.,508.,p.x+.32*(p.y-611.));
          a*=1.-smoothstep(757.,792.,p.y+.57*(p.x-344.));
          c=mix(c,key,(1.-light)*(1.-smoothstep(.16,.65,pigment.r)));
          a*=mix(1.,smoothstep(.052,.26,pigment.r),light);
          a*=1.-smoothstep(752.,788.,p.y+.45*(p.x-326.));
        }else{
          // 翼根延续同一张羽纹，并与外侧飞羽共享连续的蒙皮权重。
          float root=1.-smoothstep(746.,793.,p.x);
          vec2 inner=vec2(784.+.72*(p.x-748.),459.+.67*(p.y-459.));
          vec2 rootUV=vec2(inner.x/1672.,1.-inner.y/941.);
          vec3 base=texture2D(art,rootUV).rgb;
          c=mix(key,pigment,light);
          vec3 down=mix(texture2D(day,rootUV).rgb,base,light);
          c=mix(c,down,root);
          a*=smoothstep(966.,984.,p.x+.5*p.y);
          a*=1.-smoothstep(.33,.54,key.g);
          a*=smoothstep(727.,764.,p.x);
          a*=1.-smoothstep(532.,582.,p.y-1.15*(p.x-784.));
          a*=1.-smoothstep(604.,642.,p.y+.45*(761.-p.x));
          float edge=length((p-vec2(783.,459.))/vec2(104.,90.));
          a=mix(a,opacity*(1.-smoothstep(.81,1.,edge)),root);
          vec2 f=foldedUV*vec2(1672.,941.);
          vec3 sideColor=texture2D(sideKey,foldedUV).rgb;
          float feather=1.-smoothstep(.23,.45,sideColor.b);
          float edgeMask=smoothstep(668.,720.,f.x)*smoothstep(468.,515.,941.-f.y);
          float closed=opacity*edgeMask*feather*smoothstep(163.,176.,f.y);
          float roll=smoothstep(.12,.84,fold+.075*(foldedUV.y-.32));
          vec3 tips=texture2D(sideArt,foldedUV).rgb;
          float pit=1.-smoothstep(736.,780.,f.x);
          closed*=max(pit,smoothstep(.012,.105,max(tips.r,tips.b*.38)));
          float alpha=mix(a,closed,roll);
          c=mix(c*a,mix(sideColor,tips,light)*closed,roll)/max(.0001,alpha);
          a=mix(alpha,smoothstep(.4,.58,alpha),smoothstep(0.,.33,min(roll,1.-roll)));
        }
        if(a<.01)discard;
        gl_FragColor=vec4(c,a);
        #include <colorspace_fragment>
      }`,
  });
  const mesh=new T.SkinnedMesh(geometry,material);
  const chest=new T.Bone(), shoulder=new T.Bone(), wrist=new T.Bone();
  chest.add(shoulder);
  shoulder.add(wrist);
  const tip=new T.Bone();
  wrist.add(tip);
  wrist.position.copy(edges[0].getPoint(.48)).lerp(edges[1].getPoint(.48),.5);
  tip.position.copy(edges[0].getPoint(.72)).lerp(edges[1].getPoint(.72),.5).sub(wrist.position);
  mesh.add(chest);
  mesh.bind(new T.Skeleton([chest,shoulder,wrist,tip]));
  mesh.position.set(x,941-y,150);
  mesh.frustumCulled=false;
  let amount=0, lag=0, trail=0, speed=0;
  function update(dt:number,target:number,wave:number,still:boolean,light:number){
    material.uniforms.light.value=light;
    // 临界阻尼让反向动作继承速度，翅根不随手腕平移。
    const distance=Math.abs(amount-target);
    const rate=(isLeft?7.9:target<0?6.2:8.1)/Math.max(1,distance*1.15);
    const decay=Math.exp(-rate*dt);
    const gap=amount-target;
    const velocity=speed+rate*gap;
    amount=still?target:target+(gap+velocity*dt)*decay;
    speed=still?0:(speed-rate*velocity*dt)*decay;
    // 收翼时腕部先折起，末端飞羽稍晚跟上。左右两侧沿不同的弧线贴近脸颊。
    lag=still?amount:T.MathUtils.damp(lag,amount,12,dt);
    trail=still?amount:T.MathUtils.damp(trail,lag,14,dt);
    // 翼根经过中立位置时圆滑衔接两个方向，保留经过零点的角速度。
    const lift=positive(amount), fold=positive(-amount);
    const reach=Math.sin(lift*Math.PI), bend=Math.sin(fold*Math.PI);
    material.uniforms.fold.value=fold;
    shoulder.rotation.order="ZXY";
    shoulder.rotation.z=isLeft?-2.77*amount:1.42*amount-(foldAngle-1.42)*fold+wave*(1-lift-fold);
    shoulder.rotation.x=(isLeft?-1:1)*.68*reach+.36*bend;
    shoulder.rotation.y=isLeft?.52*reach:-.36*reach-.14*bend;
    wrist.rotation.z=(isLeft?-.29:.25)*positive(lag)+(isLeft?-.56:.31)*reach+.24*bend;
    wrist.rotation.x=(isLeft?1:-1)*.53*reach;
    tip.rotation.z=(isLeft?-.09:.13)*positive(trail)+(isLeft?-.21:.12)*reach+.43*(lag-trail);
    tip.rotation.y=.44*(amount-trail);
    const size=1+(isLeft?.30:.15)*lift-.14*reach;
    shoulder.scale.set(size,size,1);
    shoulder.position.set((isLeft?-30:-9)*lift,(isLeft?16:19)*lift+18*reach,38*lift+28*bend);
  }
  return {mesh,update,get fold(){return positive(-amount)},get lift(){return positive(amount)},dispose(){geometry.dispose();mesh.skeleton.dispose();material.dispose()}};
}

// 用两幅原画的对应点校准椭球表面投影。每行依次为正面和侧面坐标。
const landmarks=[
  [224,63,250,55],[244,105,286,94],[270,37,323,32],
  [160,80,193,59],[183,111,214,99],[240,40,292,38],[287,22,350,16],
  [315,60,373,49],[340,51,389,44],[167,123,204,122],
  [8,353,34,316],[51,264,72,233],[109,193,137,172],
  [160,96,196,79],[307,19,372,12],[346,92,384,90],
  [493,104,505,134],[567,171,562,188],[616,258,611,267],
  [583,411,610,404],[488,455,536,460],[289,526,336,518],
  [149,534,190,516],[57,465,82,451],[37,402,57,388],
  [201,396,309,384],[223,419,328,401],[309,416,409,395],
  [233,336,372,326],[255,314,385,301],[327,400,429,384],
  [198,372,296,357],[226,311,331,300],[264,294,370,284],
  [310,302,411,297],[343,361,442,348],[265,432,372,410],
  [229,359,367,348],[297,326,401,320],[288,362,405,349],
  [286,416,400,398],[246,401,378,382],
  [391,221,489,250],[430,183,512,220],[470,189,536,230],
  [520,262,568,295],[451,305,542,327],[402,263,521,283],
  [443,225,540,253],[443,255,542,278],[500,273,565,298],
  [395,249,492,282],[415,281,504,313],[474,302,555,319],
  [497,223,555,265],[504,294,566,312],[515,236,560,265],
  [395,331,501,358],[411,311,508,339],[443,334,539,374],
  [380,367,477,381],[441,350,534,380],[418,396,510,396],
  [451,401,531,392],[383,375,480,387],
  [131,266,180,248],[195,188,280,186],[300,127,387,141],
  [232,475,323,456],[415,454,494,448],[560,357,595,380],
];

function calibrate(head:T.SphereGeometry){
  const yaw=.425, roll=.167;
  const points=landmarks.map(row=>{
    const x=row[0]-315,y=315-row[1];
    const z=263*Math.sqrt(Math.max(0,1-(x/425)**2-(y/365)**2));
    const u=x*Math.cos(yaw)+z*Math.sin(yaw);
    return [x,y,row[2]-315-u*Math.cos(roll)-y*Math.sin(roll),
      303-row[3]+u*Math.sin(roll)-y*Math.cos(roll)];
  });
  // 求解平滑径向基函数，避免最近控制点切换时在眼睑和虹膜上形成折痕。
  const kernel=(x:number,y:number)=>Math.exp(-(x*x+y*y)/5400);
  const n=points.length;
  const system=points.map(([x,y,dx,dy],i)=>[
    ...points.map(([u,v],j)=>kernel(x-u,y-v)+(i===j ? .025 : 0)),dx,dy,
  ]);
  for(let i=0;i<n;i++){
    const pivot=system[i], divisor=pivot[i];
    for(let k=i;k<n+2;k++)pivot[k]/=divisor;
    for(let j=0;j<n;j++){
      if(i===j)continue;
      const row=system[j],scale=row[i];
      for(let k=i;k<n+2;k++)row[k]-=pivot[k]*scale;
    }
  }
  const p=head.getAttribute("position");
  const offsets=new Float32Array(p.count*2);
  for(let i=0;i<p.count;i++){
    if(p.getZ(i)<0)continue;
    const x=p.getX(i)*425,y=p.getY(i)*365;
    let dx=0,dy=0;
    for(let j=0;j<n;j++){
      const w=kernel(points[j][0]-x,points[j][1]-y);
      dx+=w*system[j][n];dy+=w*system[j][n+1];
    }
    const k=T.MathUtils.smoothstep(p.getZ(i),.05,.42);
    offsets[2*i]=dx*k;
    offsets[2*i+1]=dy*k;
  }
  head.setAttribute("profileOffset",new T.BufferAttribute(offsets,2));
}

export async function loadPerformance(stage:HTMLElement){
  const loader=new T.TextureLoader();
  const maps=await Promise.all(["rest","base","night-rest","night-base","read","night-read","blink"].map(async key=>{
    const map=await loader.loadAsync(import.meta.env.BASE_URL+"owlet/"+key+".png");
    map.colorSpace=T.SRGBColorSpace;
    return map;
  }));
  const camera=new T.OrthographicCamera(0,1672,941,0,1,2000);
  camera.position.z=1000;
  const body=new T.Scene(),wings=new T.Scene();
  // 让背景、胸口、头和翅膀共用同一光照进度，避免夜景中残留一帧白天的身体。
  let phase=Number(stage.dataset.night==="true");
  const light={value:phase};
  const roomUniforms={sun:{value:maps[0]},moon:{value:maps[2]},light};
  const room=new T.Mesh(new T.PlaneGeometry(1672,941),new T.ShaderMaterial({
    uniforms:roomUniforms,depthWrite:false,
    vertexShader:`
      varying vec2 coord;
      void main(){
        coord=uv;
        gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);
      }`,
    fragmentShader:`
      ${plumage}
      varying vec2 coord;
      uniform sampler2D sun,moon;
      uniform float light;
      void main(){
        gl_FragColor=vec4(surface(coord,texture2D(sun,coord).rgb,moon,light),1.);
        #include <colorspace_fragment>
      }`,
  }));
  room.position.set(836,470.5,-300);
  body.add(room);
  // 胸口采用半椭球，边缘渐隐，脚掌和背景固定。
  const breast=new T.Mesh(new T.SphereGeometry(1,64,48),new T.ShaderMaterial({
    transparent:true,
    uniforms:roomUniforms,
    vertexShader:`
      varying vec3 p;
      void main(){
        p=position;
        gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);
      }`,
    fragmentShader:`
      ${plumage}
      uniform sampler2D sun,moon;
      uniform float light;
      varying vec3 p;
      void main(){
        vec2 uv=(vec2(561.,306.)+p.xy*vec2(230.,188.))/vec2(1672.,941.);
        vec3 c=surface(uv,texture2D(sun,uv).rgb,moon,light);
        gl_FragColor=vec4(c,smoothstep(.34,.78,p.z));
        #include <colorspace_fragment>
      }`
  }));
  body.add(breast);
  // 在同一椭球上按两个相机方向投影原图，眼窝和喙随头部一起转动。
  const head=new T.SphereGeometry(1,192,128);
  calibrate(head);
  const face=new T.Mesh(head,new T.ShaderMaterial({
    transparent:true,depthWrite:false,
    uniforms:{
      lidArt:{value:maps[6]},lid:{value:0},nod:{value:0},front:{value:maps[0]},sideView:{value:maps[4]},turn:{value:0},night:light,moonFront:{value:maps[2]},moonSide:{value:maps[5]},
    },
    vertexShader:`
      uniform float turn,night,nod;
      varying vec2 uvA,uvB,screen;
      attribute vec2 profileOffset;
      vec3 orient(vec3 v,float t){
        float yaw=t*.425, roll=-.167*t;
        v.xz=mat2(cos(yaw),-sin(yaw),sin(yaw),cos(yaw))*v.xz;
        v.xy=mat2(cos(roll),sin(roll),-sin(roll),cos(roll))*v.xy;
        return v+vec3(495.,626.+t*12.-7.*sin(t*3.14159),0.);
      }
      void main(){
        vec3 p=position*vec3(425.,365.,263.);
        vec2 size=vec2(1672.,941.);
        uvA=orient(p,0.).xy/size;
        vec2 offset=profileOffset;
        // 用固定的左边界锁住植物，只有冠羽和面盘跟着颈部转动。
        float leaf=1.-smoothstep(42.,94.,abs(p.y-92.));
        float contour=smoothstep(159.+65.*leaf,245.+45.*leaf,p.x+495.);
        uvB=mix(uvA,(orient(p,1.).xy+offset)/size,contour);
        vec3 v=orient(p,turn);
        v.xy=mix(uvA*size,v.xy+offset*turn,contour);
        // 以颈部为轴轻点头，运动在面盘外缘逐渐收束。
        float neckWeight=1.-smoothstep(.72,1.,length(p.xy/vec2(342.,320.)));
        float tilt=.049*nod*neckWeight;
        v.yz=mat2(cos(tilt),sin(tilt),-sin(tilt),cos(tilt))*(v.yz-vec2(452.,0.))+vec2(452.,0.);
        screen=v.xy;
        gl_Position=projectionMatrix*modelViewMatrix*vec4(v,1.);
      }`,
    fragmentShader:`
      ${plumage}
      uniform sampler2D front,sideView,lidArt,moonFront,moonSide;
      uniform float turn,night,lid,nod;
      varying vec2 uvA,uvB,screen;
      void main(){
        vec2 uvSize=vec2(1672.,941.);
        vec2 p=screen-vec2(504.,626.);
        // 面盘之外保留静止的植物和窗影，头顶冠羽有独立的轮廓范围。
        float crown=1.-smoothstep(84.,153.,abs(p.x+56.));
        float top=1.-smoothstep(215.+86.*crown,265.+74.*crown,p.y);
        float rim=abs(p.y-6.);
        float margin=10.+32.*smoothstep(36.,125.,rim)+42.*smoothstep(125.,225.,rim);
        float edge=top*smoothstep(158.+margin,180.+margin,screen.x)
          *(1.-smoothstep(317.-max(0.,p.y-103.)*.55,359.-max(0.,p.y-103.)*.55,p.x));
        float neck=smoothstep(-250.,-201.,p.y-.18*p.x);
        float a=edge*neck*smoothstep(0.,.08,max(turn,max(abs(nod),lid)));
        if(a<.001) discard;
        vec3 openColor=surface(uvA,texture2D(front,uvA).rgb,moonFront,night);
        vec3 turnedColor=surface(uvB,texture2D(sideView,uvB).rgb,moonSide,night);
        // 两种光照都使用日间原画的喙。按侧脸的眼距定位，避开上方眼角和左侧虹膜。
        vec2 billPos=vec2(uvB.x,1.-uvB.y)*uvSize;
        vec2 billLocal=billPos-vec2(688.,374.);
        vec2 billUV=uvB-vec2(18.,0.)/uvSize;
        float topEdge=318.+.78*max(0.,billLocal.x+3.);
        float leftEdge=650.+.28*max(0.,369.-billPos.y);
        float billMask=smoothstep(topEdge-8.,topEdge+5.,billPos.y)
          *smoothstep(leftEdge-9.,leftEdge+4.,billPos.x)
          *(1.-smoothstep(722.,744.,billPos.x))*(1.-smoothstep(421.,445.,billPos.y));
        vec3 bill=texture2D(sideView,billUV).rgb;
        bill*=mix(vec3(1.),vec3(.94,.80,.77),night);
        turnedColor=mix(turnedColor,bill,billMask);
        vec3 color=mix(openColor,turnedColor,smoothstep(.315,.685,turn));
        // 上下眼睑沿眼眶合拢。睫毛跟随上眼睑移动，虹膜保持清晰。
        if(lid>0.){
          vec2 pixel=vec2(uvA.x,1.-uvA.y)*uvSize;
          bool left=pixel.x<547.;
          vec2 center=left?vec2(455.,363.):vec2(634.,249.);
          mat2 axes=mat2(.84,.543,-.543,.84);
          vec2 q=axes*(pixel-center);
          float x=q.x/(left?77.:65.);
          float shell=sqrt(max(0.,1.-x*x));
          // 两条睫毛曲线分别按原画眼角与中央位置拟合，避免下眼睑重复采样睫毛。
          float dx=q.x+(left?14.:-9.);
          float seam=(left?-19.:6.)+.0064*dx*dx;
          float line=seam+9.;
          float upper=mix(-76.*shell-8.,line,lid);
          float lower=mix(72.*shell+10.,line,pow(lid,1.52));
          float edgeDist=min(q.y-upper,lower-q.y);
          float mask=(1.-smoothstep(78.,97.,length(q)))*smoothstep(0.,.19,lid);
          float hide=1.-smoothstep(-2.,1.,edgeDist);
          float offset=q.y<upper+1.?line-upper:0.;
          offset*=smoothstep(-100.,-56.,q.y)*(1.-smoothstep(.83,1.15,abs(x)));
          vec2 source=pixel+vec2(.543,.84)*offset;
          vec3 cover=textureLod(lidArt,vec2(source.x,941.-source.y)/uvSize,0.).rgb;
          cover*=mix(vec3(1.),vec3(.88,.74,.68),night);
          float shade=1.-.30*exp(-abs(edgeDist)*.16)*sin(lid*3.14159)*mask;
          color=mix(color*shade,cover,mask*mix(hide,1.,smoothstep(.94,1.,lid)));
        }
        gl_FragColor=vec4(color,a);
        #include <colorspace_fragment>
      }`,
  }));
  face.renderOrder=1;
  body.add(face);
  let turn=0,velocity=0,aim=0,aimSpeed=0;
  const parts=[true,false].map(left=>wing(maps[1],maps[3],left,maps[4],maps[5]));
  wings.add(...parts.map(p=>p.mesh));
  let time=0,last="",changed=0,closure=0,wave=0,nod=0;
  let nextBlink=4.35;
  return {
    body,camera,wings,
    prepare(renderer:T.WebGLRenderer){
      for(const map of maps)renderer.initTexture(map);
      renderer.compile(body,camera);
      renderer.compile(wings,camera);
    },
    update(dt:number,still:boolean){
      const dark=stage.dataset.night==="true";
      phase=still?Number(dark):T.MathUtils.clamp(phase+(dark?1:-1)*dt/.38,0,1);
      light.value=T.MathUtils.smootherstep(phase,0,1);
      const inhale=still?0:Math.sin(time*2.3);
      breast.scale.set(230+inhale*3,188+inhale*4,120);
      breast.position.set(561,306+inhale*3,0);
      const pose=stage.dataset.pose;
      time+=dt;
      if(last!==pose){changed=time;last=pose??""}
      const age=time-changed;
      // 挥翅和点头共享节拍。中途切换焦点时平滑释放动作。
      const greeting=pose==="blink" && !still;
      const beat=Math.min(1,age/.9);
      const envelope=greeting?Math.sin(beat*Math.PI)**2:0;
      const waveTarget=.018*Math.sin(time*1.55)+.21*envelope*Math.sin(beat*4*Math.PI);
      wave=still?0:T.MathUtils.damp(wave,waveTarget,28,dt);
      nod=still?0:T.MathUtils.damp(nod,envelope*(.72-.34*Math.cos(beat*4*Math.PI)),18,dt);
      const reading=pose==="read";
      // 反向时延续角速度，回正先于双翼遮眼。
      const target=Number(reading);
      // 两段阻尼分别控制起势与跟随。切换焦点时保留当前位置和速度。
      const rate=reading?9:pose==="base"?9.8:13.5;
      const decay=Math.exp(-rate*dt);
      const lead=aimSpeed+rate*(aim-target);
      aim=still?target:target+(aim-target+lead*dt)*decay;
      aimSpeed=still?0:(aimSpeed-rate*lead*dt)*decay;
      const gap=turn-aim, impulse=velocity+rate*gap;
      turn=still?target:aim+(gap+impulse*dt)*decay;
      velocity=still?0:(velocity-rate*impulse*dt)*decay;
      const uniforms=face.material.uniforms;
      parts[1].update(dt,reading?-1:Number(pose==="hide"),wave,still,light.value);
      const tuck=parts[1].fold;
      const lift=Number(pose==="hide"||pose==="peek");
      parts[0].update(dt,lift*(1-T.MathUtils.smoothstep(tuck,.48,.9)),wave,still,light.value);
      if(time>nextBlink+.32)nextBlink=time+3.9+.75*Math.sin(time*2.);
      const idleBlink=pose==="base" && age>.55 && time>=nextBlink && time<nextBlink+.155;
      // 偷看时等到翅尖离开眼眶再睁眼，快速切换显隐不闪眼。
      const covering=pose==="hide"?parts[1].lift>.09 || (age>.12 && turn<.32):parts[1].lift>.83;
      const close=pose==="blink" || covering || (idleBlink && !still);
      // 眼睑的相位连续，快速反向也不会重新从睁眼开始。
      closure=still?Number(close):T.MathUtils.clamp(closure+dt*(close?8.3:-5.9),0,1);
      uniforms.lid.value=T.MathUtils.smootherstep(closure,0,1)*(1-T.MathUtils.smoothstep(turn,.04,.43));
      uniforms.nod.value=nod;
      uniforms.turn.value=turn;
      face.visible=turn>.001 || closure>0 || Math.abs(nod)>.001;
    },
    dispose(){
      room.geometry.dispose();
      room.material.dispose();
      face.geometry.dispose();
      face.material.dispose();
      breast.geometry.dispose();
      breast.material.dispose();
      parts.forEach(p=>p.dispose());
      maps.forEach(m=>m.dispose());
    },
  };
}
