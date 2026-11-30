import React from "react";
import { UPLOAD_ACCEPT } from "@ming/feature-upload-api";
import type {
  ChatUploadDuplicateFile,
  ChatUploadFailedFile,
} from "@ming/store/biz/upload-state";
import { useDrawerUploadHook } from "../hook/useDrawerUploadHook";
import { Icon } from "@ming/ui-common";

export const DrawerUpload: React.FC = () => {
  const { message, handleUpload, abortUpload, upload, failedFiles } =
    useDrawerUploadHook();
  const duplicateFiles = upload.duplicateFiles;

  if (upload.status === "uploading") {
    return (
      <button
        type="button"
        onClick={() => abortUpload()}
        className="flex w-full cursor-pointer items-center gap-3 rounded-xl px-3.5 py-2.5 text-sm font-medium text-rose-600 transition duration-200 hover:bg-rose-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-300"
      >
        <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-rose-100">
          <span className="h-2 w-2 animate-pulse rounded-full bg-rose-500" />
        </span>
        <span className="min-w-0 flex-1 truncate">{message}</span>
        <span className="ml-auto inline-flex items-center gap-1 text-xs font-medium"><Icon name="close" className="h-3.5 w-3.5" />取消</span>
      </button>
    );
  }

  return (
    <div className="flex w-full flex-col gap-1">
        <label className="flex w-full cursor-pointer items-center gap-3 rounded-xl px-3.5 py-2.5 text-sm font-medium text-slate-600 transition duration-200 hover:translate-x-0.5 hover:bg-white hover:text-slate-900 hover:shadow-sm focus-within:ring-2 focus-within:ring-blue-400">
        <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-slate-100 text-slate-500 transition group-hover:bg-blue-50 group-hover:text-blue-600">
          <Icon name="upload" className="h-4 w-4" />
        </span>
        <span className="flex-1">{message}</span>
        <span className="text-xs text-slate-400">↑</span>
        <input
          hidden
          multiple
          accept={UPLOAD_ACCEPT}
          type="file"
          onChange={(event) => handleUpload(event.target.files)}
        />
      </label>
      {duplicateFiles.length > 0 && (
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
      {failedFiles.length > 0 && (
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
