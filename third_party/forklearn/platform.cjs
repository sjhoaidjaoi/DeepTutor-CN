"use strict";
const { spawn } = require("node:child_process");
const { randomUUID } = require("node:crypto");
const { resolve } = require("node:path");
const { createInterface } = require("node:readline");

// The only transport to the owner-configured course model is a private pipe.
// Never accept URLs, API credentials, file paths or model IDs from the browser.
function createPlatform(port) {
  const jobs = new Map();
  const offline = port === 19068;
  const unavailable = "平台模型暂不可用，请联系平台负责人。";
  let worker;
  function launch() {
    if (worker) return worker;
    if (!process.env.LECTURE_PYTHON) throw Error(unavailable);
    const proc = spawn(
      process.env.LECTURE_PYTHON,
      ["-S", "-u", "-m", "scripts.lecture_model"],
      {
        cwd: resolve(__dirname, "../.."),
        stdio: ["pipe", "pipe", "inherit"],
        windowsHide: true,
      },
    );
    worker = proc;
    function fail() {
      if (proc !== worker) return;
      worker = null;
      for (const job of jobs.values()) job.finish(Error(unavailable));
    }
    proc.on("error", fail);
    proc.on("exit", fail);
    proc.stdin.on("error", fail);
    createInterface({ input: proc.stdout }).on("line", (line) => {
      let msg;
      try {
        msg = JSON.parse(line);
      } catch {
        return;
      }
      const job = jobs.get(msg.id);
      if (!job) return;
      if (msg.delta) return job.publish(msg.delta);
      job.finish(msg.error ? Error(msg.error) : null, msg);
    });
    return proc;
  }
  async function request(packet, signal, publish = () => {}) {
    if (signal?.aborted) throw Error("已取消");
    if (offline) {
      if (packet.check) return { ready: true, model: "offline-test" };
      publish("离线验证");
      return {
        answer: "离线验证完成",
        usage: { model: "offline-test", input_tokens: 1, output_tokens: 1 },
      };
    }
    if (jobs.size >= 12) throw Error("平台繁忙，请稍后再试。");
    const proc = launch();
    return new Promise((done, reject) => {
      const id = randomUUID();
      function finish(error, data) {
        if (!jobs.delete(id)) return;
        clearTimeout(timer);
        signal?.removeEventListener("abort", abort);
        if (error) reject(error);
        else done(data);
      }
      function abort() {
        if (proc.stdin.writable)
          proc.stdin.write(JSON.stringify({ id, cancel: true }) + "\n");
        finish(Error("已取消或请求超时。"));
      }
      const timer = setTimeout(abort, 150000);
      jobs.set(id, { finish, publish });
      signal?.addEventListener("abort", abort, { once: true });
      proc.stdin.write(JSON.stringify({ id, ...packet }) + "\n");
    });
  }
  async function generate({
    prompt,
    images = [],
    threadKey,
    historyMap,
    signal,
    onProgress,
    engine = "codex",
  }) {
    if (
      typeof prompt !== "string" ||
      !prompt.trim() ||
      Buffer.byteLength(prompt) > 110000 ||
      images.length > 12
    )
      throw Error("课件内容过长，请缩小范围。");
    const history = historyMap?.get(threadKey) || [];
    let chars = 0;
    const { answer, usage } = await request(
      {
        prompt,
        history,
        images: images.map(({ mimeType, base64 }) => ({ mimeType, base64 })),
      },
      signal,
      (delta) => {
        chars += delta.length;
        onProgress?.({
          phase: "writing",
          delta,
          chars,
          tokens: Math.ceil(chars / 2),
          thinkChars: 0,
          thinkTokens: 0,
        });
      },
    );
    const key = threadKey || randomUUID();
    if (historyMap) {
      const next = history
        .concat(
          { role: "user", content: prompt },
          { role: "assistant", content: answer },
        )
        .slice(-6);
      while (
        next.length &&
        next.reduce((n, m) => n + Buffer.byteLength(m.content), 0) > 24000
      )
        next.splice(0, 2);
      historyMap.set(key, next);
      if (historyMap.size > 120)
        historyMap.delete(historyMap.keys().next().value);
    }
    return { answer, usage, thread: { engine, key, model: usage.model } };
  }
  return {
    generate,
    check: () => request({ check: true }),
    close: () => worker?.stdin.end(),
  };
}
module.exports = { createPlatform };
