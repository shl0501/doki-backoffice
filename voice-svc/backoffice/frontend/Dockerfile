# 백오피스 정적 이미지 — vite로 빌드하고 nginx가 정적 파일만 서빙한다. API는 프록시하지 않는다.
# 빌드 컨텍스트는 저장소 루트다.
# 설계: docs/ARCHITECTURE.md §배포 경계

FROM node:24-alpine AS build
RUN npm install -g pnpm@10
WORKDIR /app

# 워크스페이스 매니페스트 — api-tests 는 화면 빌드에 필요 없어 --filter 로 걸러진다.
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY backoffice/package.json backoffice/
RUN pnpm install --frozen-lockfile --filter voice-svc

COPY backoffice/ backoffice/

# 브라우저가 부를 백엔드 주소 둘. 기본값은 호스트에 공개된 로컬 포트다.
#   VITE_EMOTION_VOICE_BASE = 제품 API (Studio·Blind 오디오)
#   VITE_RUN_CATALOG_BASE   = 백오피스 API (런 카탈로그·생성 잡·Voice 제작 원장)
# 값은 빌드 시점에 번들에 박힌다. 주소를 바꾸려면 다시 빌드한다:
#   docker compose build backoffice-web
ARG VITE_EMOTION_VOICE_BASE=http://localhost:8787
ARG VITE_RUN_CATALOG_BASE=http://localhost:8788
ARG VITE_API_TOKEN=
ENV VITE_EMOTION_VOICE_BASE=$VITE_EMOTION_VOICE_BASE \
    VITE_RUN_CATALOG_BASE=$VITE_RUN_CATALOG_BASE \
    VITE_API_TOKEN=$VITE_API_TOKEN
RUN pnpm --dir backoffice build

FROM nginx:alpine
COPY backoffice/frontend/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/backoffice/frontend/dist /usr/share/nginx/html
EXPOSE 80
