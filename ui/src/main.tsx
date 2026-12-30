import "@fontsource/ibm-plex-sans/latin-400.css";
import "@fontsource/ibm-plex-sans/latin-500.css";
import "@fontsource/ibm-plex-sans/latin-600.css";
import "@fontsource/ibm-plex-mono/latin-400.css";
import "./style.css";

import { domAnimation, LazyMotion, MotionConfig } from "motion/react";
import { createRoot } from "react-dom/client";

import { App } from "./App.tsx";
import { applySavedTheme } from "./theme.ts";

applySavedTheme(); // before the first drawing, so the page does not flash

// reducedMotion="user": no movement for people who switched that off on their computer.
createRoot(document.getElementById("root")!).render(
  <MotionConfig reducedMotion="user" transition={{ duration: 0.2 }}>
    <LazyMotion features={domAnimation} strict>
      <App />
    </LazyMotion>
  </MotionConfig>,
);
