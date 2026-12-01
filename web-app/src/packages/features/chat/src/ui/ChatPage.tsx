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
    uploadMessage,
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
            {uploadMessage && (
              <p className="mt-2 text-sm leading-relaxed text-gray-500">
                {uploadMessage}
              </p>
            )}
            {upload.status === "uploading" && upload.fileNames.length > 0 && (
              <small className="mt-2 block truncate text-xs text-gray-400">
                {upload.fileNames.join("、")}
              </small>
            )}
            {upload.successFiles.length > 0 && (
              <div className="mt-4 max-h-[150px] overflow-auto rounded-xl border border-gray-100 bg-gray-50 p-2 text-left">
                {upload.successFiles.map((file) => (
                  <div
                    key={file.file_id || file.filename}
                    className="flex items-center gap-2 px-2 py-2 text-xs text-gray-500"
                  >
                    <Icon name="check" className="h-4 w-4 shrink-0 text-emerald-500" />
                    <strong className="min-w-0 flex-1 truncate font-semibold text-gray-700">
                      {file.filename}
                    </strong>
                  </div>
                ))}
              </div>
            )}
            {upload.duplicateFiles.length > 0 && (
              <div className="mt-3 max-h-[150px] overflow-auto rounded-xl border border-amber-100 bg-amber-50/70 p-2 text-left">
                {upload.duplicateFiles.map((file) => (
                  <div
                    key={file.filename}
                    className="flex items-center gap-2 px-2 py-2 text-xs text-amber-700"
                  >
                    <Icon name="warning" className="h-4 w-4 shrink-0 text-amber-500" />
                    <strong className="min-w-0 flex-1 truncate font-semibold">
                      {file.filename}
                    </strong>
                    <span className="shrink-0">{t("upload.fileExists")}</span>
                  </div>
                ))}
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
