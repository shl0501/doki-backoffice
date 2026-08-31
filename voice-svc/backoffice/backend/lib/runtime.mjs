import { join } from "node:path";
import { loadEnvFile } from "node:process";

export function loadRepoEnv(repoRoot) {
  const profile = process.env.APP_ENV;
  const files = profile ? [`.env.${profile}`, ".env"] : [".env"];
  const loaded = [];
  for (const name of files) {
    try {
      loadEnvFile(join(repoRoot, name));
      loaded.push(name);
    } catch (error) {
      if (error?.code !== "ENOENT") throw error;
    }
  }
  if (profile && !loaded.includes(`.env.${profile}`)) {
    console.warn(`⚠ APP_ENV=${profile} 인데 .env.${profile} 파일이 없습니다. .env만 사용합니다.`);
  }
  return loaded;
}

export function redactSecrets(value, secrets = []) {
  let text = String(value ?? "");
  for (const secret of secrets) {
    if (secret) text = text.split(secret).join("[REDACTED]");
  }
  return text;
}

export function serializeError(error, secrets = []) {
  return {
    name: error?.name || "Error",
    message: redactSecrets(error?.message || error, secrets),
    status: error?.status,
  };
}
