// S3 호환 오브젝트 스토리지 클라이언트. 버퍼를 올리고, 키로 받아 HTTP 응답에 흘려보낸다.
// 키는 호출부가 정해서 넘기고 이 모듈은 만들지 않는다.
// 설계: docs/ARCHITECTURE.md §실행 경계

let clientPromise = null;

function loadClient(env = process.env) {
  if (!clientPromise) {
    clientPromise = import("@aws-sdk/client-s3").then((sdk) => ({
      sdk,
      client: new sdk.S3Client({
        region: env.S3_REGION || "us-east-1",
        ...(env.S3_ENDPOINT ? { endpoint: env.S3_ENDPOINT } : {}),
        forcePathStyle: env.S3_FORCE_PATH_STYLE === "true",
        credentials: env.S3_ACCESS_KEY_ID
          ? { accessKeyId: env.S3_ACCESS_KEY_ID, secretAccessKey: env.S3_SECRET_ACCESS_KEY }
          : undefined,
      }),
    }));
  }
  return clientPromise;
}

export function hasObjectStoreConfig(env = process.env) {
  return Boolean(env.S3_BUCKET);
}

export function createObjectStore(env = process.env) {
  const bucket = env.S3_BUCKET;
  if (!bucket) throw new Error("S3_BUCKET이 없습니다.");

  return {
    bucket,

    async putBuffer(key, buffer, contentType) {
      const { sdk, client } = await loadClient(env);
      await client.send(new sdk.PutObjectCommand({
        Bucket: bucket, Key: key, Body: buffer, ContentType: contentType,
      }));
      return { key, bytes: buffer.length };
    },

    /** 객체를 받아 200 + content-type(·content-length)과 함께 응답으로 흘려보낸다. */
    async streamTo(key, res) {
      const { sdk, client } = await loadClient(env);
      let response;
      try {
        response = await client.send(new sdk.GetObjectCommand({ Bucket: bucket, Key: key }));
      } catch (error) {
        // NoSuchKey(또는 404 응답)는 status 404를 실은 오류로 바꿔 던진다.
        if (error?.Code === "NoSuchKey" || error?.$metadata?.httpStatusCode === 404) {
          const missing = new Error("object not found");
          missing.status = 404;
          throw missing;
        }
        throw error;
      }
      res.writeHead(200, {
        "content-type": response.ContentType ?? "application/octet-stream",
        ...(response.ContentLength ? { "content-length": response.ContentLength } : {}),
      });
      for await (const chunk of response.Body) res.write(chunk);
      res.end();
    },
  };
}
