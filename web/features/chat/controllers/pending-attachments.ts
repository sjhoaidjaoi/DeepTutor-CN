import type { AttachmentLimits } from "@/lib/attachment-limits";
import { classifyFile, isSvgFilename } from "@/lib/doc-attachments";
import {
  extractBase64FromDataUrl,
  readFileAsDataUrl,
} from "@/lib/file-attachments";

export interface PendingAttachment {
  type: string;
  filename: string;
  base64?: string;
  previewUrl?: string;
  size?: number;
  mimeType?: string;
  /** A quote's own text (``type: "quote"``), for the composer to show. */
  text?: string;
}

/** What one composer attachment becomes on the wire. */
export function toOutgoingAttachment(attachment: PendingAttachment): {
  type: string;
  filename: string;
  base64?: string;
  mime_type?: string;
} {
  return {
    type: attachment.type,
    filename: attachment.filename,
    base64: attachment.base64,
    mime_type: attachment.mimeType,
  };
}

export type AttachmentRejectionReason =
  | "unsupported"
  | "too_large"
  | "quota";

export interface AttachmentRejection {
  name: string;
  reason: AttachmentRejectionReason;
}

export type ImageBatchRejectionReason =
  | "too_many_images"
  | "image_too_large"
  | "image_batch_too_large";

export interface ImageBatchRejection {
  reason: ImageBatchRejectionReason;
  imageCount: number;
  batchBytes: number;
  filename?: string;
}

export interface AttachmentSelection {
  accepted: File[];
  rejected: AttachmentRejection[];
  imageBatch: {
    count: number;
    bytes: number;
    rejection: ImageBatchRejection | null;
  };
}

/** Keep these aligned with the server's fixed image-security limits. */
export const MAX_CHAT_IMAGE_FILES = 6;
export const MAX_CHAT_IMAGE_FILE_BYTES = 10 * 1024 * 1024;

export function selectAttachmentFiles(
  files: File[],
  existingBytes: number,
  limits: AttachmentLimits,
  existingImageCount = 0,
): AttachmentSelection {
  const classified = files.map((file) => ({ file, kind: classifyFile(file) }));
  const images = classified.filter((item) => item.kind === "image");
  const imageCount = images.length;
  const imageBytes = images.reduce((total, item) => total + item.file.size, 0);

  let rejection: ImageBatchRejection | null = null;
  if (imageCount > 0) {
    const oversized = images.find(
      (item) => item.file.size > MAX_CHAT_IMAGE_FILE_BYTES,
    );
    if (existingImageCount + imageCount > MAX_CHAT_IMAGE_FILES) {
      rejection = {
        reason: "too_many_images",
        imageCount,
        batchBytes: imageBytes,
      };
    } else if (oversized) {
      rejection = {
        reason: "image_too_large",
        imageCount,
        batchBytes: imageBytes,
        filename: oversized.file.name,
      };
    } else if (existingBytes + imageBytes > limits.maxTotalBytes) {
      rejection = {
        reason: "image_batch_too_large",
        imageCount,
        batchBytes: imageBytes,
      };
    }
  }

  type FileDecision =
    | { accepted: true }
    | { accepted: false; reason: AttachmentRejectionReason };
  const decisions = new Map<File, FileDecision>();
  if (rejection) {
    const reason: AttachmentRejectionReason =
      rejection.reason === "image_too_large" ? "too_large" : "quota";
    for (const item of images) decisions.set(item.file, { accepted: false, reason });
  } else {
    for (const item of images) decisions.set(item.file, { accepted: true });
  }

  let runningTotal = existingBytes + (rejection ? 0 : imageBytes);
  for (const item of classified) {
    if (item.kind === "image") continue;
    if (!item.kind) {
      decisions.set(item.file, { accepted: false, reason: "unsupported" });
      continue;
    }
    if (item.file.size > limits.maxFileBytes) {
      decisions.set(item.file, { accepted: false, reason: "too_large" });
      continue;
    }
    if (runningTotal + item.file.size > limits.maxTotalBytes) {
      decisions.set(item.file, { accepted: false, reason: "quota" });
      continue;
    }
    runningTotal += item.file.size;
    decisions.set(item.file, { accepted: true });
  }

  const accepted: File[] = [];
  const rejected: AttachmentRejection[] = [];
  for (const item of classified) {
    const decision = decisions.get(item.file);
    if (decision?.accepted) {
      accepted.push(item.file);
    } else if (decision) {
      rejected.push({ name: item.file.name, reason: decision.reason });
    }
  }

  return {
    accepted,
    rejected,
    imageBatch: {
      count: imageCount,
      bytes: imageBytes,
      rejection,
    },
  };
}

export async function fileToPendingAttachment(
  file: File,
): Promise<PendingAttachment> {
  const raw = await readFileAsDataUrl(file);
  const svg = isSvgFilename(file.name) || file.type === "image/svg+xml";
  const isImage = !svg && file.type.startsWith("image/");
  return {
    type: isImage ? "image" : "file",
    filename: file.name,
    base64: extractBase64FromDataUrl(raw),
    previewUrl: isImage || svg ? raw : undefined,
    size: file.size,
    mimeType: file.type || undefined,
  };
}
