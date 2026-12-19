import assert from "node:assert/strict";
import test from "node:test";

import {
  MAX_CHAT_IMAGE_FILE_BYTES,
  MAX_CHAT_IMAGE_FILES,
  selectAttachmentFiles,
} from "../features/chat/controllers/pending-attachments";

function file(name: string, size: number, type: string): File {
  return { name, size, type } as File;
}

const MIB = 1024 * 1024;
const LIMITS = { maxFileBytes: 20 * MIB, maxTotalBytes: 25 * MIB };

test("attachment selection applies type, per-file, and total limits once", () => {
  const result = selectAttachmentFiles(
    [
      file("notes.txt", 4, "text/plain"),
      file("script.exe", 1, "application/x-msdownload"),
      file("large.pdf", 11, "application/pdf"),
      file("more.txt", 4, "text/plain"),
    ],
    3,
    { maxFileBytes: 10, maxTotalBytes: 10 },
  );

  assert.deepEqual(
    result.accepted.map((item) => item.name),
    ["notes.txt"],
  );
  assert.deepEqual(result.rejected, [
    { name: "script.exe", reason: "unsupported" },
    { name: "large.pdf", reason: "too_large" },
    { name: "more.txt", reason: "quota" },
  ]);
});

test("six 4.5 MiB images are rejected as one atomic image batch", () => {
  const files = Array.from({ length: 6 }, (_, index) =>
    file(`large-${index}.png`, Math.round(4.5 * MIB), "image/png"),
  );

  const result = selectAttachmentFiles(files, 0, LIMITS);

  assert.equal(result.accepted.length, 0);
  assert.equal(result.imageBatch.count, 6);
  assert.ok(result.imageBatch.bytes > 25 * MIB);
  assert.equal(result.imageBatch.rejection?.reason, "image_batch_too_large");
});

test("seven images are rejected by the count limit", () => {
  const files = Array.from({ length: 7 }, (_, index) =>
    file(`image-${index}.png`, 64, "image/png"),
  );

  const result = selectAttachmentFiles(files, 0, LIMITS);

  assert.equal(result.accepted.length, 0);
  assert.equal(result.imageBatch.rejection?.reason, "too_many_images");
});

test("one image over 10 MiB rejects the full image batch", () => {
  const files = [
    file("ok.png", 64, "image/png"),
    file("too-large.png", MAX_CHAT_IMAGE_FILE_BYTES + 1, "image/png"),
    file("also-ok.png", 64, "image/png"),
  ];

  const result = selectAttachmentFiles(files, 0, LIMITS);

  assert.equal(result.accepted.length, 0);
  assert.equal(result.imageBatch.rejection?.reason, "image_too_large");
  assert.equal(result.imageBatch.rejection?.filename, "too-large.png");
});

test("six legal images are accepted together", () => {
  const files = Array.from({ length: MAX_CHAT_IMAGE_FILES }, (_, index) =>
    file(`legal-${index}.png`, MIB, "image/png"),
  );

  const result = selectAttachmentFiles(files, 0, LIMITS);

  assert.equal(result.accepted.length, 6);
  assert.equal(result.imageBatch.rejection, null);
});

test("an image batch totalling exactly 25 MiB is accepted", () => {
  const files = [4, 4, 4, 4, 4, 5].map((size, index) =>
    file(`exact-${index}.png`, size * MIB, "image/png"),
  );

  const result = selectAttachmentFiles(files, 0, LIMITS);

  assert.equal(result.imageBatch.bytes, 25 * MIB);
  assert.equal(result.accepted.length, 6);
  assert.equal(result.imageBatch.rejection, null);
});

test("existing attachment count and bytes participate in the same batch decision", () => {
  const existing = [file("existing.png", MIB, "image/png")];
  const next = Array.from({ length: 6 }, (_, index) =>
    file(`next-${index}.png`, MIB, "image/png"),
  );

  const result = selectAttachmentFiles(
    next,
    existing.reduce((total, item) => total + item.size, 0),
    LIMITS,
    existing.length,
  );

  assert.equal(result.accepted.length, 0);
  assert.equal(result.imageBatch.rejection?.reason, "too_many_images");
  assert.deepEqual(existing.map((item) => item.name), ["existing.png"]);
});

test("a second batch cannot bypass the cumulative byte budget", () => {
  const first = Array.from({ length: 3 }, (_, index) =>
    file(`first-${index}.png`, Math.round(4.5 * MIB), "image/png"),
  );
  const second = Array.from({ length: 3 }, (_, index) =>
    file(`second-${index}.png`, Math.round(4.5 * MIB), "image/png"),
  );

  const firstResult = selectAttachmentFiles(first, 0, LIMITS);
  const existingBytes = firstResult.accepted.reduce((total, item) => total + item.size, 0);
  const secondResult = selectAttachmentFiles(
    second,
    existingBytes,
    LIMITS,
    firstResult.accepted.length,
  );

  assert.equal(firstResult.accepted.length, 3);
  assert.equal(secondResult.accepted.length, 0);
  assert.equal(secondResult.imageBatch.rejection?.reason, "image_batch_too_large");
  assert.ok(existingBytes + secondResult.imageBatch.bytes > LIMITS.maxTotalBytes);
});
