// Static blog SVG exporter (zero `remotion` imports).
// Run via:
//   ./node_modules/.bin/esbuild scripts/export_blog_svgs.tsx --bundle --platform=node --format=cjs | node - <storyboard.json> <outDir>

declare const require: (id: string) => any;
declare const process: { argv: string[]; exit: (code: number) => never; stderr: { write: (s: string) => void }; stdout: { write: (s: string) => void } };

import { renderToStaticMarkup } from "react-dom/server";
import { StoryboardSchema } from "../src/storyboardSchema";
import { renderStoryboardScene } from "../src/scenes/renderScene";

const fs = require("fs") as {
  readFileSync: (p: string, enc: string) => string;
  writeFileSync: (p: string, data: string, enc: string) => void;
  mkdirSync: (p: string, opts: { recursive: boolean }) => void;
};
const path = require("path") as {
  join: (...parts: string[]) => string;
  resolve: (...parts: string[]) => string;
};

function main(): void {
  const args = process.argv.slice(2);
  if (args[0] === "--check-only" && args.length >= 2) {
    const raw = JSON.parse(fs.readFileSync(path.resolve(args[1]), "utf8"));
    const parsed = StoryboardSchema.safeParse(raw);
    if (!parsed.success) {
      process.stderr.write(JSON.stringify(parsed.error.issues) + "\n");
      process.exit(1);
    }
    process.stdout.write("Storyboard Zod schema OK\n");
    return;
  }
  if (args.length < 2) {
    process.stderr.write("Usage: export_blog_svgs <storyboard.json> <outDir> | --check-only <storyboard.json>\n");
    process.exit(2);
  }
  const sbPath = path.resolve(args[0]);
  const outDir = path.resolve(args[1]);
  const raw = JSON.parse(fs.readFileSync(sbPath, "utf8"));
  const sb = StoryboardSchema.parse(raw);

  fs.mkdirSync(outDir, { recursive: true });
  const written: string[] = [];

  for (const scene of sb.scenes) {
    if (!scene.blog_embed) continue;
    const svg = renderToStaticMarkup(renderStoryboardScene(scene, 1, scene.id, false));
    if (/<style\b|<script\b|xlink:href=/i.test(svg)) {
      throw new Error(`Exported SVG for ${scene.id} contains forbidden <style>/<script>/xlink:href`);
    }
    const outPath = path.join(outDir, `${scene.id}.svg`);
    fs.writeFileSync(outPath, `${svg}\n`, "utf8");
    written.push(outPath);
  }

  process.stdout.write(`Exported ${written.length} SVG(s) to ${outDir}\n`);
}

main();
