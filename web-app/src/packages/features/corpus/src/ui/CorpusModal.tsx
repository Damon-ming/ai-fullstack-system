// web-app/src/packages/features/corpus/src/ui/CorpusModal.tsx
import { useEffect, useRef, useState } from "react";
import { useCorpusModalHook } from "../hook";
import { useTranslation } from "@ming/i18n";
import type { CorpusViewNode } from "../hook";
import { Button, Dialog, Icon } from "@ming/ui-common";
import type { UserFilesSummary } from "../api";

function SummaryDialog({
  prompt,
  onPromptChange,
  loading,
  elapsedMinutes,
  elapsedRemainder,
  elapsedDuration,
  error,
  result,
  copied,
  copyError,
  onClose,
  onRetry,
  onGenerate,
  onCopy,
}: Readonly<{
  prompt: string;
  onPromptChange: (value: string) => void;
  loading: boolean;
  elapsedMinutes: number;
  elapsedRemainder: string;
  elapsedDuration: string;
  error: boolean;
  result: UserFilesSummary | null;
  copied: boolean;
  copyError: boolean;
  onClose: () => void;
  onRetry: () => void;
  onGenerate: () => void;
  onCopy: () => void;
}>) {
  const { t } = useTranslation("corpus");

  return (
    <Dialog
      onClose={onClose}
      labelledBy="corpus-summary-title"
      describedBy="corpus-summary-content"
      zIndex={60}
      panelClassName="flex max-h-[78vh] w-full max-w-2xl flex-col overflow-hidden p-0"
    >
      <div className="border-b border-slate-100 px-6 py-5 sm:px-7">
        <h2
          id="corpus-summary-title"
          className="text-lg font-semibold tracking-tight text-slate-800"
        >
          {t("corpus.summaryTitle")}
        </h2>
        {result && (
          <p className="mt-1 text-sm text-slate-400">
            {t("corpus.summaryFileCount", { count: result.fileCount })}
          </p>
        )}
      </div>
      <div
        id="corpus-summary-content"
        className="ui-scrollbar min-h-0 flex-1 overflow-y-auto px-6 py-5 sm:px-7"
      >
        <label htmlFor="corpus-summary-prompt" className="mb-2 block text-sm font-medium text-slate-700">
          {t("corpus.summaryPromptLabel")}
        </label>
        <textarea
          id="corpus-summary-prompt"
          value={prompt}
          onChange={(event) => onPromptChange(event.target.value)}
          disabled={loading}
          maxLength={2000}
          rows={3}
          placeholder={t("corpus.summaryPromptPlaceholder")}
          className="ui-scrollbar mb-5 w-full resize-y rounded-2xl border border-slate-200 bg-slate-50 px-4 py-3 text-sm leading-6 text-slate-700 outline-none transition-colors placeholder:text-slate-400 focus:border-blue-400 focus:bg-white focus:ring-2 focus:ring-blue-100 disabled:cursor-default disabled:opacity-60"
        />
        {loading && (
          <div className="flex min-h-36 flex-col items-center justify-center gap-3 text-sm text-slate-500">
            <div className="flex items-center gap-3">
              <span className="h-5 w-5 animate-spin rounded-full border-2 border-blue-200 border-t-blue-600" />
              {t("corpus.summaryLoading")}
            </div>
            <p className="text-xs tabular-nums text-slate-400" aria-live="off">
              {elapsedMinutes > 0
                ? t("corpus.summaryElapsedMinutes", {
                    minutes: elapsedMinutes,
                    seconds: elapsedRemainder,
                  })
                : t("corpus.summaryElapsed", {
                    duration: elapsedDuration,
                  })}
            </p>
          </div>
        )}
        {error && (
          <div
            role="alert"
            className="flex min-h-36 flex-col items-center justify-center gap-4 text-sm text-rose-600"
          >
            <p>{t("corpus.summaryError")}</p>
            <Button
              variant="secondary"
              size="sm"
              cooldownMs={400}
              onClick={onRetry}
            >
              {t("corpus.summaryRetry")}
            </Button>
          </div>
        )}
        {!loading && !error && result && (
          <div className="space-y-4">
            <p className="whitespace-pre-wrap text-[15px] leading-7 text-slate-700">
              {result.summary}
            </p>
            <p className="text-right text-xs tabular-nums text-slate-400">
              {elapsedMinutes > 0
                ? t("corpus.summaryElapsedMinutes", {
                    minutes: elapsedMinutes,
                    seconds: elapsedRemainder,
                  })
                : t("corpus.summaryElapsed", {
                    duration: elapsedDuration,
                  })}
            </p>
          </div>
        )}
      </div>
      <div className="flex justify-end gap-3 border-t border-slate-100 bg-slate-50/60 px-6 py-4 sm:px-7">
        <Button variant="primary" size="sm" disabled={loading} onClick={onGenerate}>
          {t("corpus.summaryGenerate")}
        </Button>
        {result && (
          <Button variant="secondary" size="sm" onClick={onCopy}>
            {copied ? t("corpus.summaryCopied") : t("corpus.summaryCopy")}
          </Button>
        )}
        <Button variant="primary" size="sm" onClick={onClose}>
          {t("corpus.close")}
        </Button>
      </div>
      {copyError && (
        <p role="alert" className="px-7 pb-3 text-right text-xs text-rose-600">
          {t("corpus.summaryCopyError")}
        </p>
      )}
    </Dialog>
  );
}

/** 递归渲染目录树节点 */
function TreeItem({
  node,
  depth,
  currentUserId,
  onDelete,
  selectionMode,
  selectedFileIds,
  onToggleFileSelection,
  collapsedPaths,
  onToggleDirectory,
  onDownload,
  downloadingFileId,
  downloadErrorFileId,
}: Readonly<{
  node: CorpusViewNode;
  depth: number;
  currentUserId: number | null;
  onDelete: (node: CorpusViewNode) => void;
  selectionMode: boolean;
  selectedFileIds: ReadonlySet<string>;
  onToggleFileSelection: (fileId: string) => void;
  collapsedPaths: ReadonlySet<string>;
  onToggleDirectory: (path: string) => void;
  onDownload: (fileId: string) => void;
  downloadingFileId: string | null;
  downloadErrorFileId: string | null;
}>) {
  const { t } = useTranslation("corpus");
  const displayName = node.display_name;
  const [actionsOpen, setActionsOpen] = useState(false);
  const [actionsOpenUp, setActionsOpenUp] = useState(false);
  const actionsRef = useRef<HTMLDivElement>(null);

  const toggleActions = () => {
    if (actionsOpen) {
      setActionsOpen(false);
      return;
    }

    const container = actionsRef.current?.closest<HTMLElement>(
      "[data-corpus-scroll-container]",
    );
    const triggerRect = actionsRef.current?.getBoundingClientRect();
    const containerRect = container?.getBoundingClientRect();
    const menuHeight = node.owner_id === currentUserId ? 92 : 52;
    const spaceBelow =
      triggerRect && containerRect
        ? containerRect.bottom - triggerRect.bottom
        : menuHeight;

    setActionsOpenUp(spaceBelow < menuHeight);
    setActionsOpen(true);
  };

  useEffect(() => {
    if (!actionsOpen) return;
    const closeOnOutsideClick = (event: PointerEvent) => {
      if (!actionsRef.current?.contains(event.target as Node)) {
        setActionsOpen(false);
      }
    };
    document.addEventListener("pointerdown", closeOnOutsideClick);
    return () =>
      document.removeEventListener("pointerdown", closeOnOutsideClick);
  }, [actionsOpen]);

  if (node.type === "directory") {
    const hasChildren = node.children.length > 0;
    const expanded = !collapsedPaths.has(node.path);
    return (
      <div>
        <button
          type="button"
          className="flex w-full items-center gap-2.5 rounded-xl py-2 text-left text-sm text-slate-600 transition duration-150 hover:bg-blue-50/70 hover:text-slate-900 disabled:cursor-default disabled:hover:bg-transparent"
          style={{ paddingLeft: `${depth * 16 + 8}px` }}
          onClick={() => onToggleDirectory(node.path)}
          disabled={!hasChildren}
          aria-expanded={hasChildren ? expanded : undefined}
        >
          <span className="flex h-5 w-5 shrink-0 items-center justify-center text-slate-400 transition-transform duration-200">
            {hasChildren ? (
              <Icon
                name="chevronRight"
                className={`h-3.5 w-3.5 transition-transform duration-200 ${expanded ? "rotate-90" : ""}`}
              />
            ) : null}
          </span>
          <Icon
            name="folder"
            className="h-[18px] w-[18px] shrink-0 text-amber-500"
          />
          <span className="truncate font-medium">{node.display_name}</span>
        </button>
        {expanded && hasChildren && (
          <div>
            {node.children.map((child) => (
              <TreeItem
                key={`${child.type}-${child.path}`}
                node={child}
                depth={depth + 1}
                currentUserId={currentUserId}
                onDelete={onDelete}
                selectionMode={selectionMode}
                selectedFileIds={selectedFileIds}
                onToggleFileSelection={onToggleFileSelection}
                collapsedPaths={collapsedPaths}
                onToggleDirectory={onToggleDirectory}
                onDownload={onDownload}
                downloadingFileId={downloadingFileId}
                downloadErrorFileId={downloadErrorFileId}
              />
            ))}
          </div>
        )}
      </div>
    );
  }

  return (
    <div
      className={`group relative flex items-center gap-2.5 rounded-xl py-2 pr-9 text-sm text-slate-500 transition hover:bg-slate-50 ${actionsOpen ? "z-30" : ""}`}
      style={{ paddingLeft: `${depth * 16 + 8}px` }}
    >
      {selectionMode && node.owner_id === currentUserId && node.file_id ? (
        <input
          type="checkbox"
          checked={selectedFileIds.has(node.file_id)}
          onChange={() => onToggleFileSelection(node.file_id!)}
          aria-label={t("corpus.selectFile", { name: displayName })}
          className="h-4 w-4 shrink-0 cursor-pointer rounded border-slate-300 accent-blue-600"
        />
      ) : (
        <span className="w-5 shrink-0" />
      )}
      <Icon name="file" className="h-[18px] w-[18px] shrink-0 text-blue-400" />
      <span className="flex-1 truncate text-slate-700">{displayName}</span>
      <span className="shrink-0 text-[11px] tabular-nums text-slate-400">
        {node.uploadDate}
      </span>
      <span className="shrink-0 rounded-lg bg-slate-100 px-2 py-1 text-[10px] font-medium text-slate-500">
        {node.displaySize}
      </span>
      {node.file_id && (!selectionMode || node.owner_id !== currentUserId) && (
        <div
          ref={actionsRef}
          className="absolute right-1 top-1/2 -translate-y-1/2"
        >
          <button
            type="button"
            className="flex h-8 w-8 items-center justify-center rounded-lg text-slate-400 opacity-100 transition hover:bg-slate-200/70 hover:text-slate-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400 sm:opacity-0 sm:group-hover:opacity-100 sm:group-focus-within:opacity-100"
            title={t("corpus.fileActions")}
            aria-label={`${t("corpus.fileActions")} ${displayName}`}
            aria-haspopup="menu"
            aria-expanded={actionsOpen}
            onClick={toggleActions}
            onKeyDown={(event) => {
              if (event.key === "Escape") setActionsOpen(false);
            }}
          >
            <Icon name="moreVertical" className="h-4 w-4" />
          </button>
          {actionsOpen && (
            <div
              role="menu"
              aria-label={`${t("corpus.fileActions")} ${displayName}`}
              className={`absolute right-0 z-20 min-w-40 rounded-xl border border-slate-200 bg-white p-1.5 shadow-lg shadow-slate-900/10 animate-ui-rise-in ${actionsOpenUp ? "bottom-full mb-1" : "top-full mt-1"}`}
            >
              <Button
                variant="ghost"
                size="sm"
                role="menuitem"
                cooldownMs={400}
                disabled={downloadingFileId !== null}
                className="min-h-9 w-full justify-start rounded-lg px-3 py-1.5 text-left text-sm font-medium"
                onClick={() => {
                  onDownload(node.file_id!);
                  setActionsOpen(false);
                }}
              >
                <Icon name="download" className="h-4 w-4" />
                {downloadingFileId === node.file_id
                  ? t("corpus.downloading")
                  : t("corpus.download")}
              </Button>
              {node.owner_id === currentUserId && (
                <Button
                  variant="ghost"
                  size="sm"
                  role="menuitem"
                  className="min-h-9 w-full justify-start rounded-lg px-3 py-1.5 text-left text-sm font-medium text-rose-600 hover:bg-rose-50 hover:text-rose-700"
                  onClick={() => {
                    onDelete(node);
                    setActionsOpen(false);
                  }}
                >
                  <Icon name="trash" className="h-4 w-4" />
                  {t("corpus.delete")}
                </Button>
              )}
            </div>
          )}
        </div>
      )}
      {node.file_id && downloadErrorFileId === node.file_id && (
        <span
          role="alert"
          className="absolute right-10 top-1/2 -translate-y-1/2 text-[11px] text-rose-600"
        >
          {t("corpus.downloadError")}
        </span>
      )}
    </div>
  );
}

export function CorpusModal() {
  const { t } = useTranslation("corpus");
  const {
    open,
    closeCorpus,
    treeData,
    collapsedPaths,
    toggleDirectory,
    collapseAll,
    expandAll,
    allCollapsed,
    allExpanded,
    totalFileCount,
    isLoading,
    isFetching,
    isError,
    refresh,
    currentUserId,
    pendingDelete,
    requestDeleteFile,
    setPendingDelete,
    confirmDelete,
    deleting,
    deleteError,
    deletePartialResult,
    downloadFile,
    downloadingFileId,
    downloadErrorFileId,
    ownedFileCount,
    selectionMode,
    selectedFileIds,
    selectedFileCount,
    allOwnedFilesSelected,
    toggleSelectionMode,
    toggleFileSelection,
    selectAllOwnedFiles,
    requestDeleteSelected,
    requestDeleteAll,
    summaryDialogOpen,
    summaryPrompt,
    setSummaryPrompt,
    summaryLoading,
    summaryElapsedMinutes,
    summaryElapsedRemainder,
    summaryElapsedDuration,
    summaryError,
    summaryResult,
    summaryCopied,
    summaryCopyError,
    summarizeFiles,
    openSummary,
    closeSummary,
    copySummary,
  } = useCorpusModalHook();

  if (!open) return null;

  if (summaryDialogOpen) {
    return (
      <SummaryDialog
        prompt={summaryPrompt}
        onPromptChange={setSummaryPrompt}
        loading={summaryLoading}
        elapsedMinutes={summaryElapsedMinutes}
        elapsedRemainder={summaryElapsedRemainder}
        elapsedDuration={summaryElapsedDuration}
        error={summaryError}
        result={summaryResult}
        copied={summaryCopied}
        copyError={summaryCopyError}
        onClose={closeSummary}
        onRetry={() => void summarizeFiles()}
        onGenerate={() => void summarizeFiles()}
        onCopy={() => void copySummary()}
      />
    );
  }

  return (
    <Dialog
      onClose={closeCorpus}
      labelledBy="corpus-title"
      zIndex={50}
      panelClassName="flex h-[82vh] max-h-[82vh] max-w-2xl flex-col overflow-hidden"
    >
      {/* 头部 */}
      <div className="flex items-center justify-between gap-4 border-b border-slate-100 px-6 py-5 sm:px-7">
        <h2
          id="corpus-title"
          className="text-lg font-semibold tracking-tight text-slate-800"
        >
          {t("corpus.title")}
        </h2>
        <Button
          variant="secondary"
          size="sm"
          cooldownMs={400}
          disabled={summaryLoading}
          onClick={openSummary}
        >
          {t("corpus.summarize")}
        </Button>
      </div>

      {!isLoading && !isError && totalFileCount > 0 && (
        <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-slate-100 px-4 py-3 sm:px-6">
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            {selectionMode ? (
              <>
                <span className="px-2 text-xs font-medium text-slate-500">
                  {t("corpus.selectedCount", { count: selectedFileCount })}
                </span>
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={ownedFileCount === 0 || allOwnedFilesSelected}
                  onClick={selectAllOwnedFiles}
                >
                  {t("corpus.selectAllMine")}
                </Button>
                <Button
                  variant="dangerGhost"
                  size="sm"
                  disabled={selectedFileCount === 0 || deleting}
                  onClick={requestDeleteSelected}
                >
                  <Icon name="trash" className="h-4 w-4" />
                  {t("corpus.deleteSelected")}
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={deleting}
                  onClick={toggleSelectionMode}
                >
                  {t("corpus.cancelSelection")}
                </Button>
              </>
            ) : (
              <>
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={ownedFileCount === 0}
                  onClick={toggleSelectionMode}
                >
                  {t("corpus.selectFiles")}
                </Button>
                <Button
                  variant="dangerGhost"
                  size="sm"
                  disabled={ownedFileCount === 0 || deleting}
                  onClick={requestDeleteAll}
                >
                  <Icon name="trash" className="h-4 w-4" />
                  {t("corpus.deleteAllMine")}
                </Button>
              </>
            )}
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <Button
              variant="ghost"
              size="sm"
              disabled={allCollapsed}
              onClick={collapseAll}
              aria-label={t("corpus.collapseAll")}
              title={t("corpus.collapseAll")}
            >
              <Icon name="collapseAll" className="h-5 w-5" />
            </Button>
            <Button
              variant="ghost"
              size="sm"
              disabled={allExpanded}
              onClick={expandAll}
              aria-label={t("corpus.expandAll")}
              title={t("corpus.expandAll")}
            >
              <Icon name="expandAll" className="h-5 w-5" />
            </Button>
            <Button
              variant="ghost"
              size="sm"
              cooldownMs={400}
              disabled={isFetching}
              onClick={() => void refresh()}
              aria-label={t("corpus.refresh")}
              title={t("corpus.refresh")}
            >
              <Icon
                name="refresh"
                className={`h-5 w-5 ${isFetching ? "animate-spin" : ""}`}
              />
            </Button>
          </div>
        </div>
      )}

      {/* 内容 */}
      <div
        data-corpus-scroll-container
        className="ui-scrollbar min-h-0 flex-1 overflow-y-auto px-4 py-4 sm:px-6"
      >
        {isLoading && (
          <div className="flex items-center justify-center py-14 text-sm text-slate-400">
            {t("corpus.loading")}
          </div>
        )}
        {isError && (
          <div className="flex items-center justify-center py-14 text-sm text-rose-600">
            {t("corpus.error")}
          </div>
        )}
        {!isLoading && !isError && totalFileCount === 0 && (
          <div className="flex items-center justify-center py-14 text-sm text-slate-400">
            {t("corpus.empty")}
          </div>
        )}
        {!isLoading && !isError && totalFileCount > 0 && (
          <TreeItem
            node={treeData!}
            depth={0}
            currentUserId={currentUserId}
            onDelete={requestDeleteFile}
            selectionMode={selectionMode}
            selectedFileIds={selectedFileIds}
            onToggleFileSelection={toggleFileSelection}
            collapsedPaths={collapsedPaths}
            onToggleDirectory={toggleDirectory}
            onDownload={(fileId) => void downloadFile(fileId)}
            downloadingFileId={downloadingFileId}
            downloadErrorFileId={downloadErrorFileId}
          />
        )}
      </div>

      {/* 底部 */}
      {totalFileCount > 0 && (
        <div className="border-t border-slate-100 bg-slate-50/60 px-7 py-3.5 text-xs font-medium text-slate-400">
          {t("corpus.fileCount", { count: totalFileCount })}
        </div>
      )}
      {pendingDelete && (
        <Dialog
          role="alertdialog"
          zIndex={60}
          labelledBy="corpus-delete-title"
          describedBy="corpus-delete-message"
          panelClassName="max-w-sm p-7"
        >
          <h3
            id="corpus-delete-title"
            className="text-base font-semibold text-slate-800"
          >
            {t("corpus.confirmDeleteTitle")}
          </h3>
          <p
            id="corpus-delete-message"
            className="mt-2 break-all text-sm text-slate-500"
          >
            {pendingDelete.scope === "single"
              ? t("corpus.confirmDelete", {
                  name: pendingDelete.displayNames[0] ?? "",
                })
              : t(
                  pendingDelete.scope === "all"
                    ? "corpus.confirmDeleteAll"
                    : "corpus.confirmDeleteMultiple",
                  { count: pendingDelete.fileIds.length },
                )}
          </p>
          {deletePartialResult && (
            <p className="mt-3 text-sm text-amber-700">
              {t("corpus.deletePartial", {
                deleted: deletePartialResult.deletedCount,
                failed: deletePartialResult.failedCount,
              })}
            </p>
          )}
          {deleteError && (
            <p role="alert" className="mt-3 text-sm text-rose-600">
              {t("corpus.deleteError")}
            </p>
          )}
          <div className="mt-6 flex justify-end gap-3">
            <Button
              variant="secondary"
              size="sm"
              disabled={deleting}
              onClick={() => setPendingDelete(null)}
            >
              {t("corpus.cancel")}
            </Button>
            <Button
              variant="danger"
              size="sm"
              cooldownMs={400}
              disabled={deleting}
              onClick={() => void confirmDelete()}
            >
              {deleting ? t("corpus.deleting") : t("corpus.deleteConfirm")}
            </Button>
          </div>
        </Dialog>
      )}
    </Dialog>
  );
}
