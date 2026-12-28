import * as T from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { DRACOLoader } from "three/addons/loaders/DRACOLoader.js";

export async function loadOwl() {
  const decoder = new DRACOLoader().setDecoderPath(import.meta.env.BASE_URL + "draco/");
  try {
    const gltf = await new GLTFLoader().setDRACOLoader(decoder)
      .loadAsync(import.meta.env.BASE_URL + "owlet/wing.glb");
    return makeOwl(gltf.scene);
  } finally {
    decoder.dispose();
  }
}

// 虹膜沿眼球表面移动，眼睑沿弧线闭合，高光位置由入射光决定。
function makeEye(side: number) {
  const eye = new T.Mesh(new T.SphereGeometry(1, 64, 48), new T.ShaderMaterial({
    uniforms: {
      gaze: { value: new T.Vector2() }, lid: { value: 0 }, night: { value: 0 },
    },
    vertexShader: `
      varying vec3 p;
      void main(){
        p = position;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.);
      }`,
    fragmentShader: `
      varying vec3 p;
      uniform vec2 gaze;
      uniform float lid, night;
      void main(){
        vec2 d = p.xy - gaze;
        float r = length(d);
        float a = atan(d.y,d.x);
        float grain = sin(a*110.)*.06 + sin(a*68.+r*5.)*.09 + sin(a*237.)*.03;
        vec3 iris = mix(vec3(.038,.009,.002), vec3(.98,.36,.033), (.45-.52*d.y+grain)*smoothstep(.51,.69,r));
        iris *= 1.-.9*smoothstep(.74,.83,r);
        vec3 c = mix(vec3(.009,.004,.005),iris,smoothstep(.50,.55,r));
        c = mix(c, vec3(1.,.89,.74)*(.9-.44*p.y), smoothstep(.82,.836,r));
        c += vec3(.035,.037,.048)*smoothstep(.05,.62,p.y);
        c += vec3(1.)*(1.-smoothstep(.085,.105,length(d-vec2(-.20,.365))));
        c += vec3(.65)*(1.-smoothstep(.026,.042,length(d-vec2(.27,-.35))));
        float edge = p.y + .23*p.x*p.x;
        float gap = (1.-lid)*1.35;
        float cover = smoothstep(gap-.025,gap+.01,abs(edge-.085));
        vec3 feather = vec3(1.,.82,.62)*(.92+.18*p.y);
        c = mix(c,feather,cover);
        c = mix(c,vec3(.055,.012,.004),1.-smoothstep(.033,.065,abs(edge-.085-gap)));
        gl_FragColor=vec4(c*mix(vec3(1.),vec3(.55,.67,.92),night),1.);
        #include <colorspace_fragment>
      }`,
  }));
  eye.position.set(side*.427,.465,.827);
  eye.scale.set(.317,.351,.215);
  return eye;
}

function makeOwl(model: T.Group) {
  const scene = new T.Scene();
  const camera = new T.OrthographicCamera(-2.34,4.56,3.51,-.38,.1,30);
  camera.position.set(0,0,10);
  const bone = (name: string) => model.getObjectByName(name)!;
  const root = bone("Root"), spine = bone("Spine"), neck = bone("Neck");
  model.traverse(o => {
    if (!(o instanceof T.Mesh)) return;
    if (/^(Eye|Rim)/.test(o.name)) o.visible = false;
    o.frustumCulled = false;
    const fluff = o.name.startsWith("Fluff");
    o.castShadow = !fluff;
    o.receiveShadow = true;
    if (fluff) {
      o.material = o.material.clone();
      o.material.side = T.DoubleSide;
      o.material.transparent = true;
      o.material.opacity = .38;
      o.material.depthWrite = false;
    }
  });
  const sides = [-1,1].map(s => {
    const side = s < 0 ? "L" : "R";
    const eye = makeEye(s);
    neck.add(eye);
    return { s, eye, arm: bone("Arm"+side), wrist: bone("Wrist"+side) };
  });
  const sun = new T.DirectionalLight(0xfff5ed,1.65);
  sun.position.set(3,5,4);
  sun.castShadow = true;
  sun.shadow.mapSize.set(1536,1536);
  sun.shadow.normalBias = .012;
  sun.shadow.bias = -.0002;
  sun.shadow.camera.top = 3.6;
  sun.shadow.camera.bottom = -2;
  sun.shadow.camera.left = -2.5;
  sun.shadow.camera.right = 2.5;
  const rim = new T.DirectionalLight(0xffdd99,3.8);
  rim.position.set(2,4,-4);
  const sky = new T.HemisphereLight(0xfff4ea,0xffccb2,1.39);
  const floor = new T.Mesh(new T.PlaneGeometry(6,6),new T.ShadowMaterial({opacity:.19}));
  floor.rotation.x = -Math.PI / 2;
  floor.receiveShadow = true;
  const shadow = new T.Mesh(new T.PlaneGeometry(2.35,.29), new T.ShaderMaterial({
    transparent:true,depthWrite:false,
    vertexShader:`varying vec2 v;void main(){v=uv;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}`,
    fragmentShader:`varying vec2 v;void main(){gl_FragColor=vec4(.10,.032,.012,.63*exp(-18.*dot(v-.5,v-.5)));}`,
  }));
  shadow.position.set(-.05,.008,-.85);
  scene.add(model, sky, sun, rim, shadow, floor);

  let t=0, read=0, cover=0, right=0, smile=0, elapsed=10, prev="", dark=false;
  let gazeX=0,gazeY=0;
  function update(dt:number,pose:string,pointer:T.Vector3,night:boolean,still:boolean) {
    if (night!==dark) {
      dark=night;
      sky.color.set(night?0x9bbdff:0xfff4ea);
      sky.groundColor.set(night?0x847ab9:0xffccb2);
      sky.intensity=night?1.05:1.39;
      sun.color.set(night?0xaccaff:0xfff5ed);
      sun.intensity=night?1.18:1.65;
      rim.color.set(night?0x7fcfff:0xffdd99);
      rim.intensity=night?6:3.8;
    }
    if(pose!==prev){elapsed=0;prev=pose}
    t+=still?0:dt;
    elapsed+=dt;
    const damp=(a:number,b:number,k=7)=>still?b:T.MathUtils.damp(a,b,k,dt);
    read=damp(read,Number(pose==="read"));
    cover=damp(cover,Number(pose==="hide"||pose==="peek"));
    right=damp(right,Number(pose==="hide"));
    smile=damp(smile,Number(pose==="blink"));
    const breath=Math.sin(t*2.62);
    const idle=1-Math.max(read,cover,smile);
    const bounce=still?0:smile*Math.max(0,Math.sin(Math.min(1,elapsed/.66)*Math.PI));
    const glance=still?0:Math.pow(Math.max(0,Math.sin(t*.79)),8);
    const targetX=read*.48+idle*(still?0:pointer.x);
    const targetY=-read*.36+idle*(still?0:pointer.y);
    gazeX=damp(gazeX,targetX,17);
    gazeY=damp(gazeY,targetY,17);
    root.position.y=.165*bounce;
    spine.scale.y=1+.012*breath+.03*bounce;
    spine.rotation.z=.038*idle+.022*breath;
    neck.rotation.z=damp(neck.rotation.z,.33*idle+.065*smile-.094*read-.19*glance*idle+.024*breath);
    neck.rotation.y=damp(neck.rotation.y,targetX*.265+.185*read);
    neck.rotation.x=damp(neck.rotation.x,-targetY*.15+.08*read+.08*smile);
    const blink=still?0:Math.max(0,1-Math.abs(t%3.68-3.35)*8);
    for(const {s,eye,arm,wrist} of sides){
      const hide=s<0?cover:right;
      const wave=s>0?1-read:smile;
      const uniforms=eye.material.uniforms;
      uniforms.gaze.value.set(gazeX*.23-s*.068,gazeY*.18);
      uniforms.lid.value=Math.max(blink,smile*.99,T.MathUtils.smoothstep(hide,.75,.96));
      uniforms.night.value=Number(night);
      const raise=wave*(1-hide);
      const flap=smile*.23*Math.sin(elapsed*14);
      // 肩和腕沿不同的空间轨迹运动，掌面始终朝向镜头。
      const upper = new T.Vector3(.32,-.86,-.26)
        .lerp(new T.Vector3(.81,.55,.27),raise)
        .lerp(new T.Vector3(.18,.58,.79),hide);
      const lower = new T.Vector3(-.09,-.69,-.71)
        .lerp(new T.Vector3(.61,.77,.25),raise)
        .lerp(new T.Vector3(-.34,.88,.35),hide);
      const orient=(dir:T.Vector3) => {
        dir.normalize();
        dir.y*=s;
        dir.z*=s;
        const up=new T.Vector3(-dir.y,dir.x,0).normalize();
        return new T.Quaternion().setFromRotationMatrix(new T.Matrix4().makeBasis(
          dir,up,new T.Vector3().crossVectors(dir,up)));
      };
      const target=orient(upper);
      const rotation=orient(lower);
      arm.quaternion.copy(target);
      wrist.quaternion.copy(target.invert().multiply(rotation));
      wrist.rotateZ(s*(flap+.052*breath));
      const stretch=.705+.22*raise+.46*hide;
      arm.scale.setScalar(stretch);
      wrist.scale.set(1,.99,1);
    }
  }
  return {
    scene,camera,update,
    dispose(){
      const skeletons=new Set<T.Skeleton>();
      scene.traverse(o=>{
        if(o instanceof T.SkinnedMesh)skeletons.add(o.skeleton);
        if(o instanceof T.Mesh){
          o.geometry.dispose();
          for(const material of [o.material].flat())material.dispose();
        }
      });
      skeletons.forEach(s=>s.dispose());
      sun.shadow.dispose();
    },
  };
}
