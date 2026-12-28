import { useEffect, useRef, useState } from "react";
import "./OwlOrbit.css";

const poses = ["base", "read", "hide", "peek", "blink"] as const;
type Pose = typeof poses[number];

export function OwlOrbit({ pose, night }: { pose: Pose; night: boolean }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [smile, setSmile] = useState(false);
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => {
    let dispose: (() => void) | undefined;
    let active = true;
    import("./owlScene").then(({ mountOwlScene }) => {
      if (active && canvas.current) dispose = mountOwlScene(canvas.current);
    }).catch(() => { /* WebGL 不可用时仍保留角色互动 */ });
    return () => {
      active = false;
      window.clearTimeout(timer.current);
      dispose?.();
    };
  }, []);

  const greet = () => {
    window.clearTimeout(timer.current);
    setSmile(true);
    timer.current = window.setTimeout(() => setSmile(false), 900);
  };
  const current = smile && pose === "base" ? "blink" : pose;
  const preview = new URLSearchParams(location.search).has("owl-demo");
  const backdrop = preview ? "rest" : "studio";
  const nightBackdrop = preview ? "night-rest" : "moon";
  return (
    <div className="owl-stage" data-pose={current} data-night={night}>
      <img
        className="owl-room"
        src={import.meta.env.BASE_URL + "owlet/" + (night ? nightBackdrop : backdrop) + ".png"}
        alt=""
        fetchPriority="high"
      />
      {poses.map(name => (
        <img key={name} alt="" src={import.meta.env.BASE_URL + "owlet/" + (night && name !== "blink" ? "night-" : "") + name + ".png"}
          fetchPriority={name === "base" ? "high" : "low"}
          className={"owl-frame frame-" + name} data-active={name === current} />
      ))}
      <canvas ref={canvas} aria-hidden="true" />
      <button type="button" aria-label="和小翅打招呼" onClick={greet} />
    </div>
  );
}
