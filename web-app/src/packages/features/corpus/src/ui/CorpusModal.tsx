// web-app/src/packages/features/corpus/src/ui/CorpusModal.tsx
import { useEffect, useRef, useState } from "react";
import { useCorpusModalHook } from "../hook";
import { useTranslation } from "@ming/i18n";
import type { CorpusViewNode } from "../hook";
import { Button, Dialog, Icon } from "@ming/ui-common";

/** 递归渲染目录树节点 */
function TreeItem({
  node,
  depth,
  currentUserId,
  onDelete,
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
      <span className="w-5 shrink-0" />
      <Icon name="file" className="h-[18px] w-[18px] shrink-0 text-blue-400" />
      <span className="flex-1 truncate text-slate-700">{displayName}</span>
      <span className="shrink-0 text-[11px] tabular-nums text-slate-400">
        {node.uploadDate}
      </span>
      <span className="shrink-0 rounded-lg bg-slate-100 px-2 py-1 text-[10px] font-medium text-slate-500">
        {node.displaySize}
      </span>
      {node.file_id && (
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
    setPendingDelete,
    pendingDelete,
    confirmDelete,
    deleting,
    deleteError,
    downloadFile,
    downloadingFileId,
    downloadErrorFileId,
  } = useCorpusModalHook();

  if (!open) return null;

  return (
    <Dialog
      onClose={closeCorpus}
      labelledBy="corpus-title"
      zIndex={50}
      panelClassName="flex h-[82vh] max-h-[82vh] max-w-2xl flex-col overflow-hidden"
    >
      {/* 头部 */}
      <div className="flex items-center border-b border-slate-100 px-6 py-5 sm:px-7">
        <h2
          id="corpus-title"
          className="text-lg font-semibold tracking-tight text-slate-800"
        >
          {t("corpus.title")}
        </h2>
      </div>

      {/* 内容 */}
      <div
        data-corpus-scroll-container
        className="min-h-0 flex-1 overflow-y-auto px-4 py-4 sm:px-6"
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
          <>
            <div className="mb-3 flex flex-wrap justify-end gap-2 border-b border-slate-100 pb-3">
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
            <TreeItem
              node={treeData!}
              depth={0}
              currentUserId={currentUserId}
              onDelete={setPendingDelete}
              collapsedPaths={collapsedPaths}
              onToggleDirectory={toggleDirectory}
              onDownload={(fileId) => void downloadFile(fileId)}
              downloadingFileId={downloadingFileId}
              downloadErrorFileId={downloadErrorFileId}
            />
          </>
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
            {t("corpus.confirmDelete", {
              name: pendingDelete.display_name,
            })}
          </p>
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
