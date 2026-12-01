import React from "react";
import { UPLOAD_ACCEPT } from "@ming/feature-upload-api";
import type {
  ChatUploadDuplicateFile,
  ChatUploadFailedFile,
} from "@ming/store/biz/upload-state";
import { useDrawerUploadHook } from "../hook/useDrawerUploadHook";
import { Icon } from "@ming/ui-common";
import { useTranslation } from "@ming/i18n";

export const DrawerUpload: React.FC<{ collapsed?: boolean }> = ({
  collapsed = false,
}) => {
  const { t } = useTranslation("chat-drawer");
  const { message, handleUpload, abortUpload, upload, failedFiles } =
    useDrawerUploadHook();
  const duplicateFiles = upload.duplicateFiles;

  if (upload.status === "uploading") {
    return (
      <button
        type="button"
        onClick={() => abortUpload()}
        aria-label={collapsed ? t("collapsed.upload") : undefined}
        className={`group flex min-h-10 w-full items-center rounded-xl text-left text-sm font-medium text-rose-600 transition duration-200 hover:bg-rose-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-300 ${collapsed ? "justify-center px-0" : "justify-start gap-3 px-3"}`}
      >
        <span className="flex h-5 w-5 shrink-0 items-center justify-center text-rose-500">
          <span className="h-2 w-2 animate-pulse rounded-full bg-rose-500" />
        </span>
        <span className={`min-w-0 overflow-hidden whitespace-nowrap transition-[opacity,max-width] duration-200 ${collapsed ? "max-w-0 flex-none opacity-0" : "max-w-[220px] flex-1 opacity-100"}`} aria-hidden={collapsed}>{message}</span>
        <span className={`ml-auto inline-flex shrink-0 items-center gap-1 overflow-hidden whitespace-nowrap text-xs font-medium transition-[opacity,max-width] duration-200 ${collapsed ? "max-w-0 opacity-0" : "max-w-14 opacity-100"}`} aria-hidden={collapsed}><Icon name="close" className="h-3.5 w-3.5" />取消</span>
      </button>
    );
  }

  return (
    <div className="flex w-full flex-col gap-1">
      <label
        aria-label={collapsed ? t("collapsed.upload") : undefined}
        className={`group flex min-h-10 w-full cursor-pointer items-center rounded-xl text-left text-sm font-medium text-slate-600 transition duration-200 hover:bg-white hover:text-slate-900 hover:shadow-sm focus-within:ring-2 focus-within:ring-blue-400 ${collapsed ? "justify-center px-0" : "justify-start gap-3 px-3"}`}
      >
        <span className="flex h-5 w-5 shrink-0 items-center justify-center text-slate-400 transition group-hover:text-blue-600">
          <Icon name="upload" className="h-[18px] w-[18px]" />
        </span>
        <span className={`min-w-0 overflow-hidden whitespace-nowrap text-left transition-[opacity,max-width] duration-200 ${collapsed ? "max-w-0 flex-none opacity-0" : "max-w-[220px] flex-1 opacity-100"}`} aria-hidden={collapsed}>{upload.status === "error" ? t("upload.idle") : message}</span>
        <input
          hidden
          multiple
          accept={UPLOAD_ACCEPT}
          type="file"
          onChange={(event) => handleUpload(event.target.files)}
        />
      </label>
      {!collapsed && duplicateFiles.length > 0 && (
        <div className="ml-3 mt-1 space-y-1 border-l-2 border-yellow-300 pl-3">
          {duplicateFiles.map((f: ChatUploadDuplicateFile) => (
            <p key={f.filename} className="text-xs text-yellow-600">
              <span className="font-medium">{f.filename}</span>
              <span className="ml-1 text-yellow-500">
                — 已存在，跳过；来源：{f.uploader_folder}
              </span>
            </p>
          ))}
        </div>
      )}
      {!collapsed && upload.status === "success" && failedFiles.length > 0 && (
        <div className="ml-3 mt-1 space-y-1 border-l-2 border-red-300 pl-3">
          {failedFiles.map((f: ChatUploadFailedFile) => (
            <p key={f.filename} className="text-xs text-red-500">
              <span className="font-medium">{f.filename}</span>
              <span className="ml-1 text-red-400">— {f.error}</span>
            </p>
          ))}
        </div>
      )}
    </div>
  );
};
