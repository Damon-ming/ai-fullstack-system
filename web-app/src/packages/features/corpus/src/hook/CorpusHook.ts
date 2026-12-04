// web-app/src/packages/features/corpus/src/hook/CorpusHook.ts
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useAccountStore, useCorpusStore } from "@ming/store";
import type { AccountState, CorpusState } from "@ming/store";
import {
  deleteCorpusFiles,
  downloadCorpusFile,
  summarizeUserFiles,
  useCorpusQuery,
} from "../api";
import type { CorpusNode, UserFilesSummary } from "../api";
import type { CorpusViewNode, PendingCorpusDelete } from "./types";

async function copyTextToClipboard(text: string): Promise<void> {
  if (window.isSecureContext && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return;
    } catch {
      // Clipboard API may be unavailable or denied; try the browser fallback.
    }
  }

  const textArea = document.createElement("textarea");
  textArea.value = text;
  textArea.setAttribute("readonly", "");
  textArea.style.position = "fixed";
  textArea.style.left = "-9999px";
  textArea.style.top = "0";
  document.body.appendChild(textArea);
  textArea.focus();
  textArea.select();
  textArea.setSelectionRange(0, textArea.value.length);

  const copied = document.execCommand("copy");
  textArea.remove();
  if (!copied) throw new Error("Clipboard copy command failed");
}

/** 格式化文件大小，供 Hook 构造目录树展示数据。 */
export function formatFileSize(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  if (bytes >= 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} KB`;
  return `${bytes} B`;
}

function countFiles(node: CorpusNode | null | undefined): number {
  if (!node) return 0;
  if (node.type === "file") return 1;
  return node.children.reduce((count, child) => count + countFiles(child), 0);
}

function collectOwnedFiles(
  node: CorpusNode | null | undefined,
  userId: number | null,
): CorpusNode[] {
  if (!node || userId === null) return [];
  if (node.type === "file") return node.owner_id === userId ? [node] : [];
  return node.children.flatMap((child) => collectOwnedFiles(child, userId));
}

function getCollapsiblePaths(node: CorpusNode): string[] {
  if (node.type === "file" || node.children.length === 0) return [];
  return [node.path, ...node.children.flatMap(getCollapsiblePaths)];
}

export function sortCorpusNodes(nodes: CorpusNode[]): CorpusNode[] {
  return [...nodes].sort((a, b) => {
    if (a.type !== b.type) return a.type === "directory" ? -1 : 1;
    if (a.type === "directory") {
      return a.display_name.localeCompare(b.display_name);
    }
    return (Date.parse(b.created_at) || 0) - (Date.parse(a.created_at) || 0);
  });
}

export function formatUploadDate(value: string): string {
  const date = new Date(value);
  return value && !Number.isNaN(date.getTime())
    ? date.toLocaleDateString()
    : "—";
}

function toViewNode(node: CorpusNode): CorpusViewNode | null {
  const children = sortCorpusNodes(node.children)
    .map(toViewNode)
    .filter((child): child is CorpusViewNode => child !== null);

  if (node.type === "directory" && children.length === 0) return null;

  return {
    ...node,
    uploadDate: node.type === "file" ? formatUploadDate(node.created_at) : "",
    displaySize: node.type === "file" ? formatFileSize(node.size) : "",
    children,
  };
}

export function useCorpusModalHook() {
  const profile = useAccountStore((state: AccountState) => state.profile);
  const open = useCorpusStore((s: CorpusState) => s.open);
  const openCorpus = useCorpusStore((s: CorpusState) => s.openCorpus);
  const closeCorpus = useCorpusStore((s: CorpusState) => s.closeCorpus);
  const { data, isLoading, isFetching, isError, refetch } = useCorpusQuery();
  const [pendingDelete, setPendingDelete] = useState<PendingCorpusDelete | null>(
    null,
  );
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState("");
  const [deletePartialResult, setDeletePartialResult] = useState<{
    deletedCount: number;
    failedCount: number;
  } | null>(null);
  const [selectionMode, setSelectionMode] = useState(false);
  const [selectedFileIds, setSelectedFileIds] = useState<Set<string>>(
    () => new Set(),
  );
  const [downloadingFileId, setDownloadingFileId] = useState<string | null>(
    null,
  );
  const [downloadErrorFileId, setDownloadErrorFileId] = useState<string | null>(
    null,
  );
  const [summaryDialogOpen, setSummaryDialogOpen] = useState(false);
  const [summaryPrompt, setSummaryPrompt] = useState("");
  const [summaryLoading, setSummaryLoading] = useState(false);
  const [summaryElapsedMs, setSummaryElapsedMs] = useState(0);
  const summaryElapsedTenths = Math.floor(summaryElapsedMs / 100);
  const summaryElapsedMinutes = Math.floor(summaryElapsedTenths / 600);
  const summaryElapsedRemainder = ((summaryElapsedTenths % 600) / 10).toFixed(1);
  const summaryElapsedDuration = (summaryElapsedTenths / 10).toFixed(1);
  const summaryStartedAtRef = useRef<number | null>(null);
  const [summaryError, setSummaryError] = useState(false);
  const [summaryResult, setSummaryResult] = useState<UserFilesSummary | null>(null);
  const [summaryCopied, setSummaryCopied] = useState(false);
  const [summaryCopyError, setSummaryCopyError] = useState(false);
  const [collapsedPaths, setCollapsedPaths] = useState<Set<string>>(
    () => new Set(),
  );

  const handleOpen = useCallback(() => {
    setCollapsedPaths(new Set());
    setSelectionMode(false);
    setSelectedFileIds(new Set());
    openCorpus();
  }, [openCorpus]);

  useEffect(() => {
    if (open) void refetch();
  }, [open, refetch]);

  useEffect(() => {
    setSelectionMode(false);
    setSelectedFileIds(new Set());
    setPendingDelete(null);
  }, [profile.userId]);

  const refresh = useCallback(() => refetch(), [refetch]);

  const closeSummary = useCallback(() => {
    setSummaryDialogOpen(false);
  }, []);

  const openSummary = useCallback(() => {
    setSummaryError(false);
    setSummaryResult(null);
    setSummaryDialogOpen(true);
  }, []);

  useEffect(() => {
    if (!summaryLoading || summaryStartedAtRef.current === null) return;
    const startedAt = summaryStartedAtRef.current;
    const timerId = window.setInterval(() => {
      setSummaryElapsedMs(performance.now() - startedAt);
    }, 100);
    return () => window.clearInterval(timerId);
  }, [summaryLoading]);

  const summarizeFiles = useCallback(async () => {
    if (summaryLoading) return;
    const startedAt = performance.now();
    summaryStartedAtRef.current = startedAt;
    setSummaryLoading(true);
    setSummaryElapsedMs(0);
    setSummaryError(false);
    setSummaryResult(null);
    setSummaryCopied(false);
    setSummaryCopyError(false);
    try {
      const response = await summarizeUserFiles(summaryPrompt.trim() || undefined);
      const result = response.data?.result;
      if (!result?.summary) throw new Error("Summary response is empty");
      setSummaryElapsedMs(performance.now() - startedAt);
      setSummaryResult(result);
    } catch {
      setSummaryElapsedMs(performance.now() - startedAt);
      setSummaryError(true);
    } finally {
      summaryStartedAtRef.current = null;
      setSummaryLoading(false);
    }
  }, [summaryLoading, summaryPrompt]);

  const copySummary = useCallback(async () => {
    if (!summaryResult) return;
    setSummaryCopied(false);
    setSummaryCopyError(false);
    try {
      await copyTextToClipboard(summaryResult.summary);
      setSummaryCopied(true);
      window.setTimeout(() => setSummaryCopied(false), 1800);
    } catch {
      setSummaryCopyError(true);
    }
  }, [summaryResult]);

  const requestDeleteFile = useCallback((node: CorpusViewNode) => {
    if (!node.file_id) return;
    setDeleteError("");
    setDeletePartialResult(null);
    setPendingDelete({
      fileIds: [node.file_id],
      displayNames: [node.display_name],
      scope: "single",
    });
  }, []);

  const ownedFiles = useMemo(
    () => collectOwnedFiles(data?.data?.result?.root, profile.userId),
    [data, profile.userId],
  );
  const ownedFileIds = useMemo(
    () => ownedFiles.flatMap((file) => (file.file_id ? [file.file_id] : [])),
    [ownedFiles],
  );
  const ownedFilesWithIds = useMemo(
    () => ownedFiles.filter((file) => file.file_id !== null),
    [ownedFiles],
  );
  const selectedOwnedFileIds = useMemo(
    () => ownedFileIds.filter((fileId) => selectedFileIds.has(fileId)),
    [ownedFileIds, selectedFileIds],
  );

  const toggleSelectionMode = useCallback(() => {
    if (selectionMode) setSelectedFileIds(new Set());
    setSelectionMode(!selectionMode);
  }, [selectionMode]);

  const toggleFileSelection = useCallback((fileId: string) => {
    setSelectedFileIds((current) => {
      const next = new Set(current);
      if (next.has(fileId)) next.delete(fileId);
      else next.add(fileId);
      return next;
    });
  }, []);

  const selectAllOwnedFiles = useCallback(() => {
    setSelectedFileIds(new Set(ownedFileIds));
  }, [ownedFileIds]);

  const requestDeleteSelected = useCallback(() => {
    const selected = new Set(selectedOwnedFileIds);
    if (selected.size === 0) return;
    setDeleteError("");
    setDeletePartialResult(null);
    setPendingDelete({
      fileIds: selectedOwnedFileIds,
      displayNames: ownedFilesWithIds
        .filter((file) => selected.has(file.file_id!))
        .map((file) => file.display_name),
      scope: "selected",
    });
  }, [ownedFilesWithIds, selectedOwnedFileIds]);

  const requestDeleteAll = useCallback(() => {
    if (ownedFileIds.length === 0) return;
    setDeleteError("");
    setDeletePartialResult(null);
    setPendingDelete({
      fileIds: ownedFileIds,
      displayNames: ownedFilesWithIds.map((file) => file.display_name),
      scope: "all",
    });
  }, [ownedFilesWithIds, ownedFileIds]);

  const confirmDelete = useCallback(async () => {
    if (!pendingDelete || deleting) return;
    setDeleting(true);
    setDeleteError("");
    setDeletePartialResult(null);
    try {
      const response = await deleteCorpusFiles(pendingDelete.fileIds);
      const result = response.data?.result;
      if (!result) throw new Error("批量删除响应缺少结果");

      if (result.failed_file_ids.length > 0) {
        const failedIds = new Set(result.failed_file_ids);
        setPendingDelete({
          fileIds: result.failed_file_ids,
          displayNames: pendingDelete.displayNames.filter((_, index) =>
            failedIds.has(pendingDelete.fileIds[index] ?? ""),
          ),
          scope: "selected",
        });
        setDeletePartialResult({
          deletedCount: result.deleted_count,
          failedCount: result.failed_file_ids.length,
        });
      } else {
        setPendingDelete(null);
        setSelectionMode(false);
        setSelectedFileIds(new Set());
      }
      await refetch();
    } catch {
      setDeleteError("corpus.deleteError");
    } finally {
      setDeleting(false);
    }
  }, [deleting, pendingDelete, refetch]);

  const downloadFile = useCallback(
    async (fileId: string) => {
      if (downloadingFileId) return;
      setDownloadingFileId(fileId);
      setDownloadErrorFileId(null);
      try {
        const file = await downloadCorpusFile(fileId);
        const binary = atob(file.contentBase64);
        const bytes = Uint8Array.from(
          binary,
          (character) => character.codePointAt(0) ?? 0,
        );
        const url = URL.createObjectURL(new Blob([bytes]));
        const anchor = document.createElement("a");
        anchor.href = url;
        anchor.download = file.fileName;
        anchor.click();
        window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      } catch {
        setDownloadErrorFileId(fileId);
      } finally {
        setDownloadingFileId(null);
      }
    },
    [downloadingFileId],
  );

  const totalFileCount = useMemo(
    () => countFiles(data?.data?.result?.root),
    [data],
  );
  const treeData = useMemo(
    () => {
      const root = data?.data?.result?.root;
      return root ? toViewNode(root) : null;
    },
    [data],
  );
  const collapsiblePaths = useMemo(
    () => (treeData ? getCollapsiblePaths(treeData) : []),
    [treeData],
  );
  const toggleDirectory = useCallback((path: string) => {
    setCollapsedPaths((current) => {
      const next = new Set(current);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });
  }, []);
  const collapseAll = useCallback(() => {
    setCollapsedPaths(new Set(collapsiblePaths));
  }, [collapsiblePaths]);
  const expandAll = useCallback(() => {
    setCollapsedPaths(new Set());
  }, []);

  return {
    open,
    openCorpus: handleOpen,
    closeCorpus,
    treeData,
    collapsedPaths,
    toggleDirectory,
    collapseAll,
    expandAll,
    allCollapsed: collapsiblePaths.every((path) => collapsedPaths.has(path)),
    allExpanded: collapsiblePaths.every((path) => !collapsedPaths.has(path)),
    totalFileCount,
    ownedFileCount: ownedFiles.length,
    selectionMode,
    selectedFileIds,
    selectedFileCount: selectedOwnedFileIds.length,
    allOwnedFilesSelected:
      ownedFileIds.length > 0 && selectedOwnedFileIds.length === ownedFileIds.length,
    toggleSelectionMode,
    toggleFileSelection,
    selectAllOwnedFiles,
    requestDeleteSelected,
    requestDeleteAll,
    isLoading,
    isFetching,
    isError,
    refresh,
    currentUserId: profile.userId,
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
    summaryDialogOpen,
    summaryPrompt,
    setSummaryPrompt,
    summaryLoading,
    summaryElapsedMs,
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
  };
}
