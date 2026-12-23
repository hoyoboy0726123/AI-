import { createRoot } from "react-dom/client";
import { openLive } from "./api";
import { App } from "./App";
import "./style.css";

openLive();
createRoot(document.getElementById("root")!).render(<App />);

// 讓瀏覽器可以把它裝成 App；程式沒開的時候顯示中文說明，而不是瀏覽器的錯誤頁
if (import.meta.env.PROD && "serviceWorker" in navigator)
  navigator.serviceWorker.register("/studio/sw.js").catch(() => {});
