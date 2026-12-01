// web-app/src/packages/features/chat-drawer/src/hook/useDrawerUploadHook.ts
import { useMemo, useRef, useCallback } from "react";
import {
  uploadFiles as uploadFilesFromApi,
  UploadFileSizeError,
} from "@ming/feature-upload-api";
import { useChatUploadStore } from "@ming/store/biz/upload-state";
import { useTranslation } from "@ming/i18n";
import { createLogger } from "@ming/core-log";
import { useClickThrottle } from "@ming/ui-common";

const log = createLogger("chat-drawer/upload");

export function useDrawerUploadHook() {
  const { t } = useTranslation("chat-drawer");
  const upload = useChatUploadStore((s) => s.upload);
  const startUpload = useChatUploadStore((s) => s.startUpload);
  const finishUpload = useChatUploadStore((s) => s.finishUpload);
  const closeUpload = useChatUploadStore((s) => s.closeUpload);

  // TODO: 将上传 controller 和取消流程收拢到共享的上传编排中，
  // 避免 Drawer 与弹窗各自调用本 Hook 时拿到不同 controller；
  // 同时将 AbortError 识别为“已取消”而不是上传失败，并评估服务端断连后的任务中止。
  /** 当前进行中的上传控制器，用于主动取消 */
  const abortControllerRef = useRef<AbortController | null>(null);

  /** 取消当前进行中的上传 */
  const abortUpload = useCallback(() => {
    if (abortControllerRef.current) {
      log.debug("abortUpload triggered");
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
  }, []);

  // 根据 status + 结果数据生成 i18n 文案
  const message = useMemo(() => {
    switch (upload.status) {
      case "uploading":
        return t("upload.uploading");
      case "error":
        return upload.failedFiles[0]?.error || t("upload.error");
      case "duplicate":
        return t("upload.success_with_duplicates", {
          success_count: "0",
          duplicate_count: String(upload.duplicateFiles.length),
        } as any);
      case "success": {
        const { successFiles, duplicateFiles, failedFiles } = upload;
        if (failedFiles.length > 0) {
          const opts = {
            success_count: String(successFiles.length),
            failed_count: String(failedFiles.length),
          };
          return t("upload.success_with_failed", opts as any);
        }
        if (duplicateFiles.length > 0) {
          const opts = {
            success_count: String(successFiles.length),
            duplicate_count: String(duplicateFiles.length),
          };
          return t("upload.success_with_duplicates", opts as any);
        }
        return t("upload.success_allIndexed");
      }
      default:
        return t("upload.idle");
    }
  }, [
    upload.status,
    upload.successFiles,
    upload.duplicateFiles,
    upload.failedFiles,
    t,
  ]);

  const handleUpload = async (fileList?: FileList | null) => {
    const files = fileList ? Array.from(fileList) : [];
    if (!files.length) return;

    // 为本次上传创建独立的控制器（先取消上一次，防止并发）
    abortControllerRef.current?.abort();
    const controller = new AbortController();
    abortControllerRef.current = controller;

    startUpload(files.map((file) => file.name));
    try {
      // 先让 loading 弹窗完成一次渲染，再进行可能同步失败的本地校验。
      await new Promise<void>((resolve) => window.setTimeout(resolve, 0));
      if (controller.signal.aborted) {
        abortControllerRef.current = null;
        closeUpload();
        return;
      }

      const response = await uploadFilesFromApi(files, controller.signal);
      if (controller.signal.aborted) {
        log.debug("upload aborted by user");
        closeUpload();
        return;
      }
      abortControllerRef.current = null;
      const successFiles = Array.isArray(response?.success_files)
        ? response.success_files
        : [];
      const duplicateFiles = Array.isArray(response?.duplicate_files)
        ? response.duplicate_files
        : [];
      const failedFiles = Array.isArray(response?.failed_files)
        ? response.failed_files
        : [];
      // 有任意成功文件时展示成功；只有全部文件重复时展示黄色重复状态；
      // 其余无成功结果（失败或响应结果缺失）按失败处理。
      const status =
        successFiles.length > 0
          ? "success"
          : duplicateFiles.length === files.length &&
              duplicateFiles.length > 0 &&
              failedFiles.length === 0
            ? "duplicate"
            : "error";
      finishUpload(status, successFiles, duplicateFiles, failedFiles);
    } catch (error) {
      if (error instanceof UploadFileSizeError) {
        const message = t("upload.fileTooLarge", {
          file_name: error.fileName,
          max_size_mb: error.maxSizeMb,
        });
        finishUpload("error", [], [], [
          { filename: error.fileName, error: message },
        ]);
      } else {
        finishUpload("error");
      }
    }
  };

  const throttledHandleUpload = useClickThrottle(handleUpload);

  return {
    upload,
    message,
    handleUpload: throttledHandleUpload,
    abortUpload,
    failedFiles: upload.failedFiles,
  };
}
