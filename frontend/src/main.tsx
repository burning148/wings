import { lazy, StrictMode, Suspense } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import "./index.css";

// 仅在开发模式且 URL 携带 ?variant= 或访问 /prototype/flagship1 时挂载旗舰 1 一次性三端交互原型；
// 生产构建中 import.meta.env.DEV 为 false，原型代码块将被完全剔除。
const isFlagship1Prototype =
  import.meta.env.DEV &&
  typeof window !== "undefined" &&
  (new URLSearchParams(window.location.search).has("variant") ||
    window.location.pathname.startsWith("/prototype/flagship1"));

const Flagship1PrototypeHost = isFlagship1Prototype
  ? lazy(() => import("./prototype/flagship1/Flagship1PrototypeHost"))
  : null;

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    {Flagship1PrototypeHost ? (
      <Suspense fallback={null}>
        <Flagship1PrototypeHost />
      </Suspense>
    ) : (
      <App />
    )}
  </StrictMode>,
);
