import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, HashRouter } from "react-router-dom";
import App from "./App";
import "./styles.css";
import "./brand.css";

// HashRouter only for single-file SAMPLE previews (VITE_ROUTER=hash);
// production uses clean URLs so /t/:token tracking links work as sent by SMS.
const Router = import.meta.env.VITE_ROUTER === "hash" ? HashRouter : BrowserRouter;
createRoot(document.getElementById("root")!).render(
  <StrictMode><Router><App /></Router></StrictMode>,
);

// Offline shell only; API/tracking are never cached (see public/sw.js).
if ("serviceWorker" in navigator && import.meta.env.PROD) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => { /* shell still works online */ });
  });
}
