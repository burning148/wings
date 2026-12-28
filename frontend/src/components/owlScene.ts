import { makeBlink } from "./owlGaze";
import { loadOwl } from "./owlRig";
import * as THREE from "three";

// 透视相机让靠近镜头的光尘更大，鼠标移动时产生视差。
export function mountOwlScene(canvas: HTMLCanvasElement) {
  const renderer = new THREE.WebGLRenderer({ canvas, alpha: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  renderer.autoClear = false;
  let disposed = false;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFShadowMap;
  let owl: Awaited<ReturnType<typeof loadOwl>> | undefined;
  const stage = canvas.parentElement!;
  const blink = makeBlink(stage);
  let demo: Awaited<ReturnType<typeof import("./owlPerformance").loadPerformance>> | undefined;
  if (new URLSearchParams(location.search).has("owl-demo")) {
    import("./owlPerformance").then(module=>module.loadPerformance(stage)).then(result=>{
      if(disposed) result.dispose();
      else {
        result.prepare(renderer);
        result.update(0,true);
        demo=result;
        stage.toggleAttribute("data-performance",true);
      }
    }).catch(error=>console.error("动作预览加载失败",error));
  } else if (new URLSearchParams(location.search).has("owl-preview")) loadOwl().then(model => {
    if (disposed) model.dispose();
    else owl = model;
  }).catch(error => console.error("小翅模型加载失败", error));
  const camera = new THREE.PerspectiveCamera(50, 1, .1, 20);
  const scene = new THREE.Scene();
  const dust = new THREE.BufferGeometry();
  const points = new Float32Array(180 * 3);
  for (let i = 0; i < points.length; i += 3) {
    points[i] = Math.random() * 12 - 6;
    points[i + 1] = Math.random() * 8 - 4;
    points[i + 2] = -2 - Math.random() * 6;
  }
  dust.setAttribute("position", new THREE.BufferAttribute(points, 3));
  const glow = new THREE.ShaderMaterial({
    transparent: true,
    depthWrite: false,
    uniforms: { time: { value: 0 } },
    vertexShader: `
      uniform float time;
      varying float light;
      void main() {
        vec3 p = position;
        float phase = time + p.z * 6.;
        p.x += .17 * sin(phase);
        p.y = mod(p.y + time * .15 + 4., 8.) - 4.;
        vec4 mv = modelViewMatrix * vec4(p, 1.);
        gl_Position = projectionMatrix * mv;
        gl_PointSize = 45. / -mv.z;
        light = .26 + .24 * sin(phase * 2.);
      }`,
    fragmentShader: `
      varying float light;
      void main() {
        float r = length(gl_PointCoord - .5);
        gl_FragColor = vec4(1., .99, .85, light * (1. - smoothstep(.02, .48, r)));
      }`,
  });
  scene.add(new THREE.Points(dust, glow));
  const resize = new ResizeObserver(() => {
    renderer.setSize(canvas.clientWidth, canvas.clientHeight, false);
    camera.aspect = canvas.clientWidth / Math.max(1, canvas.clientHeight);
    camera.updateProjectionMatrix();
  });
  resize.observe(canvas);
  const target = new THREE.Vector3();
  const follow = (e: PointerEvent) => {
    const bounds = canvas.getBoundingClientRect();
    target.set(Math.tanh(((e.clientX-bounds.left)/bounds.width-.34)*4), Math.tanh((.35-(e.clientY-bounds.top)/bounds.height)*4), 0);
  };
  window.addEventListener("pointermove", follow);
  const motion = matchMedia("(prefers-reduced-motion: reduce)");
  let last = 0;
  const cursor = new THREE.Vector3();
  function update() {
    renderer.setAnimationLoop(time => {
      renderer.clear();
      const dt = Math.max(0, Math.min(.1, (time - last) / 1000));
      last = time;
      if (!owl && !demo) blink.update(dt,motion.matches);
      if (owl) {
        owl.update(dt, stage.dataset.pose ?? "base", cursor, stage.dataset.night === "true", motion.matches);
        renderer.render(owl.scene, owl.camera);
        renderer.clearDepth();
        if (!canvas.dataset.ready) canvas.dataset.ready = "true";
      }
      if (demo) {
        // 拆分慢帧，保持手腕和眼睑的时序与刷新率无关。
        const steps=Math.max(1,Math.ceil(dt*120));
        for(let i=0;i<steps;i++) demo.update(dt/steps,motion.matches);
        renderer.render(demo.body,demo.camera);
        renderer.clearDepth();
        renderer.render(demo.wings,demo.camera);
        if (!canvas.dataset.ready) canvas.dataset.ready="true";
      } else if (!owl) {
        if (canvas.dataset.ready) delete canvas.dataset.ready;
        if (!canvas.dataset.eyes) canvas.dataset.eyes = "true";
      }
      if (motion.matches) return;
      camera.position.lerp(target, .045);
      glow.uniforms.time.value = time * .00055;
      renderer.render(scene, camera);
    });
  }
  update();
  motion.addEventListener("change", update);
  return () => {
    motion.removeEventListener("change", update);
    window.removeEventListener("pointermove", follow);
    resize.disconnect();
    renderer.setAnimationLoop(null);
    dust.dispose();
    glow.dispose();
    disposed = true;
    stage.removeAttribute("data-performance");
    demo?.dispose();
    blink.dispose();
    owl?.dispose();

    renderer.dispose();
  };
}
