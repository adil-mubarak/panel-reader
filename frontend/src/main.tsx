import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
// Fonts are bundled locally (OFL-1.1) so the app makes no third-party font requests.
import "@fontsource-variable/fraunces/opsz.css";
import "@fontsource-variable/fraunces/opsz-italic.css";
import "@fontsource-variable/plus-jakarta-sans/index.css";
import { App } from "./App";
import { initTheme } from "./theme";
import "./styles.css";

initTheme();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
