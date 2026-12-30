import { lazy, StrictMode, Suspense } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import "./index.css";

// 仅在开发模式且 URL 携带 ?variant= 或访问 /prototype/flagship23 时挂载旗舰 2 & 3 一次性 B 端交互原型；
// 生产构建中 import.meta.env.DEV 为 false，原型代码块将被完全剔除。
const isFlagship23Prototype =
  import.meta.env.DEV &&
  typeof window !== "undefined" &&
  (new URLSearchParams(window.location.search).has("variant") ||
    window.location.pathname.startsWith("/prototype/flagship23"));

const Flagship23PrototypeHost = isFlagship23Prototype
  ? lazy(() => import("./prototype/flagship23/Flagship23PrototypeHost"))
  : null;

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    {Flagship23PrototypeHost ? (
      <Suspense fallback={null}>
        <Flagship23PrototypeHost />
      </Suspense>
    ) : (
      <App />
    )}
  </StrictMode>,
);
