import { createRoot } from "react-dom/client";
import { openLive } from "./api";
import { App } from "./App";
import "./style.css";

openLive();
createRoot(document.getElementById("root")!).render(<App />);
