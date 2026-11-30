// web-app/src/packages/features/corpus/src/ui/CorpusModal.tsx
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
}: Readonly<{
  node: CorpusViewNode;
  depth: number;
  currentUserId: number | null;
  onDelete: (node: CorpusViewNode) => void;
  collapsedPaths: ReadonlySet<string>;
  onToggleDirectory: (path: string) => void;
}>) {
  const { t } = useTranslation("corpus");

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
          <span className="truncate font-medium">{node.name}</span>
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
              />
            ))}
          </div>
        )}
      </div>
    );
  }

  return (
    <div
      className="group flex items-center gap-2.5 rounded-xl py-2 text-sm text-slate-500 transition hover:bg-slate-50"
      style={{ paddingLeft: `${depth * 16 + 8}px` }}
    >
      <span className="w-5 shrink-0" />
      <Icon name="file" className="h-[18px] w-[18px] shrink-0 text-blue-400" />
      <span className="flex-1 truncate text-slate-700">{node.name}</span>
      <span className="shrink-0 text-[11px] tabular-nums text-slate-400">
        {node.uploadDate}
      </span>
      <span className="shrink-0 rounded-lg bg-slate-100 px-2 py-1 text-[10px] font-medium text-slate-500">
        {node.displaySize}
      </span>
      {node.owner_id === currentUserId && node.file_id && (
        <button
          type="button"
          className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-slate-300 opacity-0 transition hover:bg-rose-50 hover:text-rose-600 group-hover:opacity-100 focus:opacity-100"
          title={t("corpus.delete")}
          aria-label={`${t("corpus.delete")} ${node.name}`}
          onClick={() => onDelete(node)}
        >
          <Icon name="close" className="h-4 w-4" />
        </button>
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
    isError,
    currentUserId,
    setPendingDelete,
    pendingDelete,
    confirmDelete,
    deleting,
    deleteError,
  } = useCorpusModalHook();

  if (!open) return null;

  return (
    <Dialog
      onClose={closeCorpus}
      labelledBy="corpus-title"
      zIndex={50}
      panelClassName="flex max-h-[82vh] max-w-2xl flex-col overflow-hidden"
    >
      {/* 头部 */}
      <div className="flex items-center justify-between border-b border-slate-100 px-6 py-5 sm:px-7">
        <h2
          id="corpus-title"
          className="text-lg font-semibold tracking-tight text-slate-800"
        >
          {t("corpus.title")}
        </h2>
        <button
          type="button"
          className="flex h-9 w-9 items-center justify-center rounded-xl text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400"
          onClick={closeCorpus}
          aria-label={t("corpus.close")}
        >
          <Icon name="close" className="h-4 w-4" />
        </button>
      </div>

      {/* 内容 */}
      <div className="flex-1 overflow-y-auto px-4 py-4 sm:px-6">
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
                <Icon name="collapseAll" className="h-4 w-4" />
              </Button>
              <Button
                variant="ghost"
                size="sm"
                disabled={allExpanded}
                onClick={expandAll}
                aria-label={t("corpus.expandAll")}
                title={t("corpus.expandAll")}
              >
                <Icon name="expandAll" className="h-4 w-4" />
              </Button>
            </div>
            <TreeItem
              node={treeData!}
              depth={0}
              currentUserId={currentUserId}
              onDelete={setPendingDelete}
              collapsedPaths={collapsedPaths}
              onToggleDirectory={toggleDirectory}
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
            {t("corpus.confirmDelete", { name: pendingDelete.name })}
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
