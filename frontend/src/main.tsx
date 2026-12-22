import { lazy, StrictMode, Suspense } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import "./index.css";

// 仅在开发模式且 URL 携带 ?variant= 或访问 /prototype/multistep-hitl 时挂载一次性 UI 原型；
// 生产构建中 import.meta.env.DEV 为 false，原型代码块将被完全剔除。
const isMultistepPrototype =
  import.meta.env.DEV &&
  typeof window !== "undefined" &&
  (new URLSearchParams(window.location.search).has("variant") ||
    window.location.pathname.startsWith("/prototype/multistep-hitl"));

const MultistepHitlPrototypeHost = isMultistepPrototype
  ? lazy(() => import("./prototype/MultistepHitlPrototypeHost"))
  : null;

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    {MultistepHitlPrototypeHost ? (
      <Suspense fallback={null}>
        <MultistepHitlPrototypeHost />
      </Suspense>
    ) : (
      <App />
    )}
  </StrictMode>,
);
