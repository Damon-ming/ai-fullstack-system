// web-app/src/packages/features/chat/src/ui/ChatPage.tsx
import { ChatDrawer } from "@ming/feature-chat-drawer-api";
import { CorpusModal } from "@ming/feature-corpus-api";
import { SearchModal } from "@ming/feature-search-api";
import { ChatChatroom } from "@ming/feature-chat-chatroom-api";
import { AccountDialog } from "@ming/feature-account-api";
import React, { useEffect } from "react";
import { useChatPageHook } from "../hook";
import { i18n, useTranslation } from "@ming/i18n";
import { Button, Dialog, Icon } from "@ming/ui-common";

export const ChatPage: React.FC = () => {
  const { t } = useTranslation("chat-page");
  const {
    chatSessionId,
    searchOpen,
    closeSearch,
    loadHistory,
    upload,
    closeUpload,
    abortUpload,
    corpusOpen,
  } = useChatPageHook();

  // 页面关闭/刷新前取消进行中的上传，避免服务端继续空跑
  useEffect(() => {
    const handleBeforeUnload = () => {
      if (upload.status === "uploading") {
        abortUpload();
      }
    };
    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => {
      window.removeEventListener("beforeunload", handleBeforeUnload);
    };
  }, [abortUpload, upload.status]);

  const switchLang = () => {
    i18n.changeLanguage(i18n.language === "zh" ? "en" : "zh");
  };

  const handleSearchSelect = async (id: string) => {
    await loadHistory(id);
    closeSearch();
  };

  return (
    <div className="relative flex h-full w-full overflow-hidden bg-[#f3f6fb] font-sans text-slate-800">
      {/* 右上角语言切换小图标 */}
      <button
        type="button"
        onClick={switchLang}
        className="fixed right-5 top-4 z-50 flex h-10 items-center justify-center rounded-2xl border border-white/80 bg-white/85 px-3 text-xs font-semibold tracking-wide text-slate-500 shadow-lg shadow-slate-900/5 backdrop-blur transition duration-200 hover:-translate-y-0.5 hover:text-blue-600 hover:shadow-xl focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400"
        aria-label="Switch language"
      >
        {i18n.language === "zh" ? "EN" : "中"}
      </button>

      {/* 主内容区 */}
      <div className="flex w-full min-h-0 flex-1">
        <ChatDrawer />
        <ChatChatroom key={chatSessionId} />
      </div>

      {/* 账户弹窗 —— 由 account 模块自包含渲染 */}
      <AccountDialog />

      {/* 上传弹窗 */}
      {upload.status !== "idle" && (
        <Dialog
          onClose={upload.status === "uploading" ? undefined : closeUpload}
          zIndex={20}
          labelledBy="upload-title"
          panelClassName="max-w-[440px] px-8 py-9 text-center"
        >
            <div
              className={`mx-auto mb-5 flex h-16 w-16 items-center justify-center rounded-[22px] text-3xl font-extrabold shadow-sm ${
                upload.status === "uploading"
                  ? "bg-blue-50 text-blue-500"
                  : upload.status === "success"
                    ? "bg-emerald-50 text-emerald-600"
                    : upload.status === "duplicate"
                      ? "bg-amber-50 text-amber-600"
                      : "bg-red-50 text-red-500"
              }`}
            >
              {upload.status === "uploading" ? (
                <Icon name="upload" className="h-7 w-7" />
              ) : upload.status === "success" ? (
                <Icon name="check" className="h-7 w-7" />
              ) : (
                <Icon name="warning" className="h-7 w-7" />
              )}
            </div>
            <h2
              id="upload-title"
              className="text-xl font-semibold text-gray-800"
            >
              {upload.status === "uploading"
                ? t("upload.uploading")
                : upload.status === "success"
                  ? t("upload.success")
                  : upload.status === "duplicate"
                    ? t("upload.fileExists")
                    : t("upload.error")}
            </h2>
            {upload.fileNames.length > 0 && (
              <p className="mt-2 text-sm leading-relaxed text-gray-500">
                {t("upload.totalCount", { count: upload.fileNames.length })}
              </p>
            )}
            {upload.status === "uploading" && upload.fileNames.length > 0 && (
              <small className="mt-2 block truncate text-xs text-gray-400">
                {upload.fileNames.join("、")}
              </small>
            )}
            {upload.status !== "uploading" && upload.fileNames.length > 0 && (
              <div className="mt-4 max-h-[210px] divide-y divide-gray-100 overflow-auto rounded-xl border border-gray-100 bg-gray-50 p-2 text-left">
                {upload.fileNames.map((fileName, index) => {
                  const failedFile = upload.failedFiles.find(
                    (file) => file.filename === fileName,
                  );
                  const outcome = upload.successFiles.some(
                    (file) => file.filename === fileName,
                  )
                    ? "success"
                    : upload.failedFiles.some(
                          (file) => file.filename === fileName,
                        )
                      ? "failed"
                      : upload.duplicateFiles.some(
                            (file) => file.filename === fileName,
                          )
                        ? "duplicate"
                        : "failed";
                  const outcomeLabel =
                    outcome === "success"
                      ? t("upload.fileSuccess")
                      : outcome === "duplicate"
                        ? t("upload.fileDuplicate")
                        : t("upload.fileFailed");
                  const outcomeClassName =
                    outcome === "success"
                      ? "bg-emerald-50 text-emerald-700"
                      : outcome === "duplicate"
                        ? "bg-amber-50 text-amber-700"
                        : "bg-rose-50 text-rose-700";

                  return (
                    <div key={`${fileName}-${index}`} className="px-2 py-2">
                      <div className="flex items-center gap-3 text-sm">
                        <span className="min-w-0 flex-1 truncate text-gray-700">
                          {index + 1}. {fileName}
                        </span>
                        <span
                          className={`shrink-0 rounded-full px-2.5 py-1 text-xs font-semibold ${outcomeClassName}`}
                        >
                          {outcomeLabel}
                        </span>
                      </div>
                      {failedFile?.error && (
                        <p className="mt-1 break-words pl-4 text-xs leading-relaxed text-rose-500">
                          {failedFile.error}
                        </p>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
            {upload.status === "uploading" ? (
              <Button
                variant="danger"
                onClick={abortUpload}
                className="mt-6 min-w-[120px]"
              >
                取消上传
              </Button>
            ) : (
              <Button
                variant="primary"
                onClick={closeUpload}
                className="mt-6 min-w-[120px]"
              >
                {t("upload.close")}
              </Button>
            )}
        </Dialog>
      )}

      {/* 搜索弹窗 —— 由 search 模块自包含渲染 */}
      {searchOpen && <SearchModal onSelect={handleSearchSelect} />}

      {/* 知识库弹窗 —— 由 corpus 模块自包含渲染 */}
      {corpusOpen && <CorpusModal />}
    </div>
  );
};
