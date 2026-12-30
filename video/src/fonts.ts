import { useEffect, useState } from "react";
import { continueRender, delayRender, staticFile } from "remotion";

let loadPromise: Promise<void> | null = null;
let editorialLoadPromise: Promise<void> | null = null;

function registerFaces(specs: { family: string; file: string; weight: string; style?: string }[]): Promise<void> {
  const faces = specs.map(
    (s) =>
      new FontFace(s.family, `url(${staticFile(s.file)})`, {
        weight: s.weight,
        style: s.style ?? "normal",
      }),
  );
  return Promise.all(
    faces.map((f) =>
      f.load().then((loaded) => {
        document.fonts.add(loaded);
      }),
    ),
  ).then(() => undefined);
}

export function loadLatoFonts(): Promise<void> {
  if (typeof document === "undefined") {
    return Promise.resolve();
  }
  if (!loadPromise) {
    loadPromise = registerFaces([
      { family: "Lato", file: "fonts/Lato-Regular.ttf", weight: "400" },
      { family: "Lato", file: "fonts/Lato-Bold.ttf", weight: "700" },
      { family: "Lato", file: "fonts/Lato-Black.ttf", weight: "900" },
    ]).catch((err) => {
      console.warn("[fonts] Failed to load local Lato OFL fonts; falling back to system-ui:", err);
    });
  }
  return loadPromise;
}

export function loadEditorialFonts(): Promise<void> {
  if (typeof document === "undefined") {
    return Promise.resolve();
  }
  if (!editorialLoadPromise) {
    // Strictly weights 400 and 700 across Noto Serif Display, Noto Serif, and Lato — zero faux-bold!
    editorialLoadPromise = registerFaces([
      { family: "Noto Serif Display", file: "fonts/NotoSerifDisplay-Regular.ttf", weight: "400", style: "normal" },
      { family: "Noto Serif Display", file: "fonts/NotoSerifDisplay-Bold.ttf", weight: "700", style: "normal" },
      { family: "Noto Serif", file: "fonts/NotoSerif-Regular.ttf", weight: "400", style: "normal" },
      { family: "Noto Serif", file: "fonts/NotoSerif-Bold.ttf", weight: "700", style: "normal" },
      { family: "Noto Serif", file: "fonts/NotoSerif-Italic.ttf", weight: "400", style: "italic" },
      { family: "Noto Serif", file: "fonts/NotoSerif-BoldItalic.ttf", weight: "700", style: "italic" },
      { family: "Lato", file: "fonts/Lato-Regular.ttf", weight: "400", style: "normal" },
      { family: "Lato", file: "fonts/Lato-Bold.ttf", weight: "700", style: "normal" },
      { family: "Lato", file: "fonts/Lato-Italic.ttf", weight: "400", style: "italic" },
    ]).catch((err) => {
      console.warn("[fonts] Failed to load local editorial fonts; falling back to Georgia/system-ui:", err);
    });
  }
  return editorialLoadPromise;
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

export function useEditorialFonts(): void {
  const [handle] = useState(() =>
    typeof document === "undefined" ? null : delayRender("Loading local editorial serif & Lato fonts"),
  );
  useEffect(() => {
    let active = true;
    loadEditorialFonts().finally(() => {
      if (active && handle !== null) {
        continueRender(handle);
      }
    });
    return () => {
      active = false;
    };
  }, [handle]);
}
