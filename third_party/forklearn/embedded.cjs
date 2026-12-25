"use strict";
const { createServer } = require("./server");
const { createPlatform } = require("./platform.cjs");
const port = Number(process.argv[2]);
if (!process.env.FORKLEARN_HOME || ![19067, 19068].includes(port))
  throw Error("Use scripts.lecture_local");
const platform = createPlatform(port);
const unavailable = async () => {
  throw Error("请使用平台助教");
};
const api = {
  status: () => ({ managed: true }),
  ask: (prompt, threadKey, signal, onProgress, images) =>
    platform.generate({ prompt, threadKey, signal, onProgress, images }),
};
const server = createServer(unavailable, {}, api, {
  creds: { managed: true, status: () => ({}), models: () => [] },
  directLlm: platform.generate,
  models: async () => [],
});
server.listen(port, "127.0.0.1", () =>
  console.log("ForkLearn listening on", port),
);
platform
  .check()
  .then(({ model }) => console.log("平台课程模型已就绪", model))
  .catch(() => console.log("平台模型未就绪，仍可阅读本地资料"));
process.stdin.resume();
process.stdin.once("end", () => {
  platform.close();
  process.exit(0);
});
