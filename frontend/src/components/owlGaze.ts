// 未启用三维表演时，保留原图的自然眨眼。
export function makeBlink(stage: HTMLElement) {
  let time=0;
  function update(dt:number, still:boolean) {
    const state=stage.dataset.pose;
    time+=dt;
    const closed=state==="blink" || (state==="base" && !still && time%4.7>4.49);
    if (closed !== stage.hasAttribute("data-closed")) stage.toggleAttribute("data-closed",closed);
  }
  return {update,dispose(){stage.removeAttribute("data-closed")}};
}
