"use strict";

const dns = require("node:dns");
const net = require("node:net");

function isLoopback(host) {
  if (host === undefined || host === null || host === "") return true;
  const text = String(host).trim().toLowerCase().replace(/^\[|\]$/g, "").split("%")[0];
  if (text === "localhost" || text === "localhost.localdomain") return true;
  if (text.startsWith("127.")) return true;
  return text === "::1" || text === "0:0:0:0:0:0:0:1";
}

function connectHost(args) {
  const first = args[0];
  if (typeof first === "string" && !/^\d+$/.test(first)) return first;
  if (first && typeof first === "object") return first.host ?? first.path;
  return args[1];
}

const originalConnect = net.Socket.prototype.connect;
net.Socket.prototype.connect = function connect(...args) {
  const host = connectHost(args);
  if (String(host).startsWith("\\\\.\\pipe\\") || isLoopback(host)) {
    return originalConnect.apply(this, args);
  }
  const error = new Error(`Phase 01-R2 denied external Node target: ${host}`);
  error.code = "EACCES";
  process.nextTick(() => this.destroy(error));
  return this;
};

const originalLookup = dns.lookup;
dns.lookup = function lookup(host, ...args) {
  if (!isLoopback(host)) {
    const callback = args.at(-1);
    const error = new Error(`Phase 01-R2 denied external DNS lookup: ${host}`);
    error.code = "EAI_NONAME";
    process.nextTick(() => callback(error));
    return {};
  }
  return originalLookup.call(this, host, ...args);
};

const originalGetaddrinfo = dns.promises.lookup;
dns.promises.lookup = async function lookup(host, options) {
  if (!isLoopback(host)) {
    const error = new Error(`Phase 01-R2 denied external DNS lookup: ${host}`);
    error.code = "EAI_NONAME";
    throw error;
  }
  return originalGetaddrinfo.call(this, host, options);
};
