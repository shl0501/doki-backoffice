// 배치 A/B CLI의 인자 파싱과 범위 검사.
//
// 파서는 검증된 옵션 객체를, usageText()는 엔트리가 출력할 도움말 문자열을 반환한다.
// 옵션 이름은 허용 목록으로, 숫자 값은 범위로 검사한다.
const BOOLEAN_FLAGS = ["help", "dry-run", "classify-only", "generate-script"];
const VALUE_FLAGS = [
  "set", "server", "text", "text-file", "repeat", "temperature", "top-p", "output-dir",
  "script-brief", "classification-file", "model", "classifier-model", "service-tier",
];

function assertKnown(key) {
  if (BOOLEAN_FLAGS.includes(key) || VALUE_FLAGS.includes(key)) return key;
  const hint = key === "profiles" ? " (세트는 이제 --set=<이름>으로 고른다)"
    : key === "config" ? " (Fish 기본값은 백엔드가 든다)"
      : "";
  throw new Error(`알 수 없는 옵션입니다: --${key}${hint}`);
}

export function parseRouterCli(argv) {
  const args = {};
  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    if (arg === "--") {
      continue;
    }
    if (arg === "--help" || arg === "-h") {
      args.help = true;
      continue;
    }
    if (arg === "--dry-run") {
      args["dry-run"] = true;
      continue;
    }
    if (arg === "--classify-only") {
      args["classify-only"] = true;
      continue;
    }
    if (arg === "--generate-script") {
      args["generate-script"] = true;
      continue;
    }
    if (!arg.startsWith("--")) throw new Error(`알 수 없는 인자입니다: ${arg}`);
    const equalsIndex = arg.indexOf("=");
    if (equalsIndex !== -1) {
      const key = arg.slice(2, equalsIndex);
      const value = arg.slice(equalsIndex + 1);
      if (!key || value === "") throw new Error(`${arg} 형식을 확인하세요.`);
      args[assertKnown(key)] = value;
      continue;
    }
    const key = assertKnown(arg.slice(2));
    const value = argv[index + 1];
    if (!value || value.startsWith("--")) throw new Error(`${arg} 값을 입력하세요.`);
    args[key] = value;
    index += 1;
  }
  return args;
}

export function numberOption(args, key, fallback, min, max, { exclusiveMin = false, integer = false } = {}) {
  if (args[key] === undefined) return fallback;
  const value = Number(args[key]);
  const belowMin = exclusiveMin ? value <= min : value < min;
  if (!Number.isFinite(value) || belowMin || value > max || (integer && !Number.isInteger(value))) {
    throw new Error(`--${key} 값이 허용 범위를 벗어났습니다.`);
  }
  return value;
}

export function usageText({ defaultServer, defaultSet }) {
  return `Fish Audio A/B batch (baseline vs routed)

Runs against the product API (${defaultServer}) — start it from the product repository first.
(This repo's "pnpm.cmd serve" starts the backoffice API, not the product API.)

Usage:
  node ./voice-lab/tools/run-ab-batch.mjs [options]

Options:
  --set <name>            Voice set from GET /voices (default: ${defaultSet})
  --server <url>          Product API base URL (default: ${defaultServer}, env EMOTION_VOICE_SERVER)
  --text <text>           Script text
  --text-file <path>      UTF-8 script file (default: ./voice-lab/assets/emotion-coverage-script.txt)
  --repeat <1..10>        A/B repetitions (default: 1)
  --temperature <0..1>    Fish sampling temperature (default: recipe evaluation_defaults)
  --top-p <0..1>          Fish nucleus sampling value, 0 excluded (default: recipe evaluation_defaults)
  --output-dir <path>     Exact result directory
  --generate-script       Generate a new 16-line script before classification
  --script-brief <text>   Scenario guidance for script generation
  --classification-file <path>
                          Use a reviewed classification JSON without OpenAI
  --classify-only         Classify without any Fish TTS calls
  --model <id>            Fish TTS model (must be in GET /voices models)
  --classifier-model <id> Classifier model (must be in GET /voices classifier_models)
  --service-tier <tier>   OpenAI processing queue: default | fast
  --dry-run               Show sentence/call plan without API calls or files
  --help                  Show this help

TTS calls Fish from this process; the request recipe comes from GET /tts/recipe on the product API.
  FISH_AUDIO_API_KEY       this repo's .env — Fish billing lands on this key
  API_TOKEN                product API bearer token (only if the product API sets one)
  OPENAI_API_KEY           needed here for --generate-script only
  RUN_CATALOG_SERVER       backoffice API that stores run records in its own Postgres + S3
`;
}
