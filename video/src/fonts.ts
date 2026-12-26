import { useEffect, useState } from "react";
import { continueRender, delayRender, staticFile } from "remotion";

let loadPromise: Promise<void> | null = null;

export function loadLatoFonts(): Promise<void> {
  if (typeof document === "undefined") {
    return Promise.resolve();
  }
  if (!loadPromise) {
    const faces = [
      new FontFace("Lato", `url(${staticFile("fonts/Lato-Regular.ttf")})`, { weight: "400" }),
      new FontFace("Lato", `url(${staticFile("fonts/Lato-Bold.ttf")})`, { weight: "700" }),
      new FontFace("Lato", `url(${staticFile("fonts/Lato-Black.ttf")})`, { weight: "900" }),
    ];
    loadPromise = Promise.all(
      faces.map((f) =>
        f.load().then((loaded) => {
          document.fonts.add(loaded);
        }),
      ),
    )
      .then(() => undefined)
      .catch((err) => {
        console.warn("[fonts] Failed to load local Lato OFL fonts; falling back to system-ui:", err);
      });
  }
  return loadPromise;
}

export function ensureLatoFonts(): void {
  void loadLatoFonts();
}

export function useLatoFonts(): void {
  const [handle] = useState(() =>
    typeof document === "undefined" ? null : delayRender("Loading local Lato OFL fonts"),
  );
  useEffect(() => {
    let active = true;
    loadLatoFonts().finally(() => {
      if (active && handle !== null) {
        continueRender(handle);
      }
    });
    return () => {
      active = false;
    };
  }, [handle]);
}
