# 백오피스 API 이미지 — 런 카탈로그·생성 잡·Voice 제작 원장 면을 서빙한다.
# 빌드 컨텍스트는 저장소 루트이고, DATABASE_URL·S3_*는 런타임 env로 받는다.
# 설계: docs/ARCHITECTURE.md §배포 경계

FROM node:24-alpine
RUN npm install -g pnpm@10
WORKDIR /app

# 워크스페이스 전 패키지의 매니페스트 — backoffice/frontend/Dockerfile의 같은 블록과 함께 고친다.
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY backoffice/package.json backoffice/package.json
COPY voice-lab/package.json voice-lab/package.json
RUN pnpm install --frozen-lockfile --prod --filter voice-svc...

# 백엔드 소스만 담는다. 화면은 nginx 이미지가 따로 짓는다.
COPY backoffice/backend/ backoffice/backend/

EXPOSE 8788
CMD ["node", "backoffice/backend/bin/serve.mjs"]
