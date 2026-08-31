import { rm } from "node:fs/promises";
import { join } from "node:path";

export function workDirectory(runDirectory, ...segments) {
  return join(runDirectory, ".work", ...segments);
}

export async function cleanWorkDirectory(path) {
  await rm(path, { recursive: true, force: true });
}
