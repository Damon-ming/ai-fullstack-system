// web-app/src/packages/features/chat-chatroom/src/ui/ChatChatroom.tsx

import React, { useRef, useEffect, useLayoutEffect, useState } from "react";
// SECURITY: react-markdown v9 默认不渲染原始 HTML（<script> 等被转义为纯文本），
// 因此当前配置下反射型 XSS 不成立（P1-12 评估通过）。
// 禁止添加 rehype-raw 插件——它会绕过 HTML 转义，引入 XSS 漏洞。
// 上公网时考虑加 rehype-sanitize 做白名单纵深防御。
import ReactMarkdown from "react-markdown";
import { useChatMessageStateHook } from "../hook/useChatMessageStateHook";
import {
  useChatSendStreamHook,
  formatMessageTime,
} from "../hook/useChatSendStreamHook";
import { useChatReferenceDisplayHook } from "../hook/useChatReferenceDisplayHook";
import { useTranslation } from "@ming/i18n";
import type { ChatMessage } from "../hook/types";
import { Icon, useClickThrottle } from "@ming/ui-common";

const COMPOSER_MIN_HEIGHT = 32;
const COMPOSER_MAX_HEIGHT = 200;

function AnimatedDots({ className = "" }: Readonly<{ className?: string }>) {
  return (
    <span
      aria-hidden="true"
      className={`ml-1 inline-flex h-4 items-center gap-1 align-middle ${className}`}
    >
      <span className="h-1 w-1 animate-bounce rounded-full bg-current [animation-delay:0ms] motion-reduce:animate-none" />
      <span className="h-1 w-1 animate-bounce rounded-full bg-current [animation-delay:140ms] motion-reduce:animate-none" />
      <span className="h-1 w-1 animate-bounce rounded-full bg-current [animation-delay:280ms] motion-reduce:animate-none" />
    </span>
  );
}

/**
 * 单条消息内容渲染 —— 替代原嵌套三元，用早期返回扁平化分支。
 * - 占位消息：展示生成中提示和跳动圆点
 * - 助手正文：可选 reasoning 面板 + 正文 Markdown
 * - 用户消息：纯文本
 */
function MessageBody({
  message,
  setMessages,
}: Readonly<{
  message: ChatMessage;
  setMessages: (
    updater: ChatMessage[] | ((messages: ChatMessage[]) => ChatMessage[]),
  ) => void;
}>) {
  const { t } = useTranslation("chat-chatroom");

  // 分支 1：流式占位 —— 服务端尚未返回正文 / 推理，且未出错
  if (message.pending && !message.reasoning && !message.errorMsg) {
    return (
      <span aria-label={t("generatingAnswerAria")}>
        {t("generatingAnswer")}
        <AnimatedDots />
      </span>
    );
  }

  // 分支 2：助手消息 —— 可选 reasoning 折叠面板 + 正文
  if (message.role === "assistant") {
    return (
      <>
        {message.reasoning && (
          <div className="mb-3 overflow-hidden rounded-2xl border border-slate-200/80 bg-slate-50/80">
            <button
              type="button"
              onClick={() =>
                setMessages((prev) =>
                  prev.map((m) =>
                    m.id === message.id
                      ? { ...m, reasoningCollapsed: !m.reasoningCollapsed }
                      : m,
                  ),
                )
              }
              className="flex w-full items-center gap-2.5 px-4 py-3 text-sm text-slate-600 select-none cursor-pointer transition hover:bg-white/70"
            >
              <span
                className={`inline-block text-[10px] text-slate-400 transition-transform duration-200 ${
                  message.reasoningCollapsed ? "" : "rotate-90"
                }`}
              >
                ▶
              </span>
              <span className="font-medium">
                {message.isReasoning ? t("reasoning") : t("reasoningProcess")}
              </span>
              {message.isReasoning && (
                <AnimatedDots className="text-gray-400" />
              )}
            </button>
            {!message.reasoningCollapsed && (
              <div className="border-t border-slate-200/70 px-4 py-3 text-sm leading-7 text-slate-500 [&_p]:my-2 [&_p:first-child]:mt-0 [&_p:last-child]:mb-0 [&_pre]:my-3 [&_pre]:overflow-x-auto [&_pre]:rounded-xl [&_pre]:bg-slate-900 [&_pre]:p-4 [&_pre]:text-slate-100 [&_code]:rounded [&_code]:bg-slate-200/70 [&_code]:px-1 [&_code]:py-0.5 [&_pre_code]:bg-transparent [&_pre_code]:p-0">
                <ReactMarkdown>{message.reasoning}</ReactMarkdown>
              </div>
            )}
          </div>
        )}
        {message.content && !message.pending && (
          <div className="text-slate-800 [&_p]:my-3 [&_p:first-child]:mt-0 [&_p:last-child]:mb-0 [&_h1]:mb-3 [&_h1]:mt-6 [&_h1]:text-xl [&_h1]:font-semibold [&_h2]:mb-2 [&_h2]:mt-5 [&_h2]:text-lg [&_h2]:font-semibold [&_h3]:mb-2 [&_h3]:mt-4 [&_h3]:font-semibold [&_ul]:my-3 [&_ul]:list-disc [&_ul]:space-y-1 [&_ul]:pl-6 [&_ol]:my-3 [&_ol]:list-decimal [&_ol]:space-y-1 [&_ol]:pl-6 [&_blockquote]:my-3 [&_blockquote]:border-l-2 [&_blockquote]:border-blue-300 [&_blockquote]:pl-4 [&_blockquote]:text-slate-600 [&_pre]:my-4 [&_pre]:overflow-x-auto [&_pre]:rounded-2xl [&_pre]:bg-slate-900 [&_pre]:p-4 [&_pre]:text-sm [&_pre]:leading-6 [&_pre]:text-slate-100 [&_code]:rounded-md [&_code]:bg-slate-100 [&_code]:px-1.5 [&_code]:py-0.5 [&_code]:font-mono [&_code]:text-[0.9em] [&_pre_code]:bg-transparent [&_pre_code]:p-0 [&_a]:text-blue-600 [&_a]:underline [&_hr]:my-5 [&_hr]:border-slate-200">
            <ReactMarkdown>{message.content}</ReactMarkdown>
          </div>
        )}
        {message.errorMsg && (
          <div className="mt-3 rounded-xl border border-rose-100 bg-rose-50 px-3.5 py-2.5 text-sm leading-relaxed text-rose-700">
            {message.errorMsg}
          </div>
        )}
      </>
    );
  }

  // 分支 3：用户消息 —— 纯文本
  return <span className="whitespace-pre-wrap">{message.content}</span>;
}

export const ChatChatroom: React.FC = () => {
  const { t } = useTranslation("chat-chatroom");
  const { input, setInput, sending, messages, setMessages, reason, setReason } =
    useChatMessageStateHook();
  const { sendStream, abortStream } = useChatSendStreamHook();
  const {
    formatReference,
    downloadReference,
    downloadingFileId,
    downloadErrorFileId,
  } = useChatReferenceDisplayHook();
  const send = sendStream;
  const throttledSend = useClickThrottle(send);
  const throttledDownloadReference = useClickThrottle(downloadReference);

  const messageContainerRef = useRef<HTMLDivElement>(null);
  const composerInputRef = useRef<HTMLTextAreaElement>(null);
  const [isUserScrollUp, setIsUserScrollUp] = useState(false);
  const scrollAnimationFrameRef = useRef<number | null>(null);
  const [copiedMessageId, setCopiedMessageId] = useState<string | null>(null);

  useLayoutEffect(() => {
    const textarea = composerInputRef.current;
    if (!textarea) return;

    // 先重置高度，才能在删除内容时同步收缩；超过上限后由 textarea 自身滚动。
    textarea.style.height = "auto";
    const contentHeight = textarea.scrollHeight;
    textarea.style.height = `${Math.min(
      Math.max(contentHeight, COMPOSER_MIN_HEIGHT),
      COMPOSER_MAX_HEIGHT,
    )}px`;
    textarea.style.overflowY =
      contentHeight > COMPOSER_MAX_HEIGHT ? "auto" : "hidden";
    if (contentHeight <= COMPOSER_MAX_HEIGHT) textarea.scrollTop = 0;
  }, [input]);

  const handleScroll = () => {
    const container = messageContainerRef.current;
    if (!container) return;
    const { scrollTop, scrollHeight, clientHeight } = container;
    const isAtBottom = scrollHeight - scrollTop - clientHeight < 10;
    setIsUserScrollUp(!isAtBottom);
  };

  const scrollToBottom = () => {
    const container = messageContainerRef.current;
    if (!container) return;
    if (scrollAnimationFrameRef.current !== null) {
      window.cancelAnimationFrame(scrollAnimationFrameRef.current);
    }

    const startTop = container.scrollTop;
    const initialDistance = container.scrollHeight - container.clientHeight - startTop;
    if (initialDistance <= 0) {
      setIsUserScrollUp(false);
      return;
    }

    // 800px 距离约 1 秒；距离短时放慢，距离长时加快。
    const duration = Math.min(1800, Math.max(350, 1000 * (800 / initialDistance)));
    const startTime = performance.now();
    const animate = (now: number) => {
      const progress = Math.min((now - startTime) / duration, 1);
      const easedProgress =
        progress < 0.5
          ? 4 * progress * progress * progress
          : 1 - Math.pow(-2 * progress + 2, 3) / 2;
      const maxScrollTop = container.scrollHeight - container.clientHeight;
      container.scrollTop = startTop + (maxScrollTop - startTop) * easedProgress;

      if (progress < 1) {
        scrollAnimationFrameRef.current =
          window.requestAnimationFrame(animate);
      } else {
        container.scrollTop = container.scrollHeight - container.clientHeight;
        scrollAnimationFrameRef.current = null;
        setIsUserScrollUp(false);
      }
    };
    scrollAnimationFrameRef.current = window.requestAnimationFrame(animate);
  };

  const copyMessage = async (message: string, messageId: string) => {
    try {
      await navigator.clipboard.writeText(message);
    } catch {
      const textArea = document.createElement("textarea");
      textArea.value = message;
      textArea.style.position = "fixed";
      textArea.style.opacity = "0";
      document.body.appendChild(textArea);
      textArea.select();
      document.execCommand("copy");
      textArea.remove();
    }
    setCopiedMessageId(messageId);
    window.setTimeout(() => setCopiedMessageId(null), 1200);
  };

  useEffect(() => {
    const container = messageContainerRef.current;
    if (!container || isUserScrollUp) return;
    container.scrollTop = container.scrollHeight;
  }, [messages, isUserScrollUp]);

  useEffect(() => {
    if (!sending) {
      window.requestAnimationFrame(() => composerInputRef.current?.focus());
    }
  }, [sending]);

  useEffect(
    () => () => {
      if (scrollAnimationFrameRef.current !== null) {
        window.cancelAnimationFrame(scrollAnimationFrameRef.current);
      }
    },
    [],
  );

  // 页面关闭/刷新前取消进行中的请求，避免服务端继续空跑
  useEffect(() => {
    const handleBeforeUnload = () => {
      abortStream();
    };
    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => {
      window.removeEventListener("beforeunload", handleBeforeUnload);
    };
  }, [abortStream]);

  return (
    <main className="relative flex min-h-0 flex-1 flex-col items-center overflow-hidden bg-[radial-gradient(ellipse_at_top,_var(--tw-gradient-stops))] from-white via-slate-50 to-[#f3f6fb] px-0 pt-12">
      {/* ===== 消息列表 ===== */}
      {messages.length > 0 && (
        <section
          ref={messageContainerRef}
          onScroll={handleScroll}
          className={`ui-scrollbar flex w-full max-w-5xl min-h-0 flex-1 flex-col gap-8 overflow-y-auto px-4 pb-8 sm:px-7 lg:px-10 ${
            isUserScrollUp ? "" : "ui-scrollbar-hidden"
          }`}
        >
          {messages.map((message) => (
            <div
              key={message.id}
              className={`group relative flex animate-ui-rise-in ${message.role === "user" ? "justify-end" : "justify-start"}`}
            >
              <div
                className={`relative w-fit max-w-[25%] ${message.role === "assistant" ? "max-w-[50%]" : ""}`}
              >
                <div
                  className={`w-fit max-w-full whitespace-normal break-words [overflow-wrap:anywhere] rounded-2xl p-4 text-[15px] leading-7 ${
                    message.role === "user"
                      ? "bg-gradient-to-br from-blue-600 to-indigo-600 text-white shadow-lg shadow-blue-900/10"
                      : "border border-white bg-white/85 text-slate-800 shadow-[0_8px_30px_-22px_rgba(15,23,42,0.32)] ring-1 ring-slate-200/60 backdrop-blur-sm"
                  }`}
                >
                  <MessageBody message={message} setMessages={setMessages} />
                </div>
                {message.role === "assistant" &&
                  Boolean(message.references?.length) && (
                    <section
                      aria-label={t("references")}
                      className="mt-4 space-y-2.5"
                    >
                      <h3 className="flex items-center gap-2 px-1 text-sm font-semibold uppercase tracking-[0.12em] text-slate-400">
                        <span className="h-px w-4 bg-slate-300" />
                        {t("references")}
                      </h3>
                      {message.references?.map((reference, index) => {
                        const display = formatReference(reference);
                        return (
                          <button
                            type="button"
                            key={`${reference.fileName}-${index}`}
                            disabled={
                              !reference.fileId || downloadingFileId !== null
                            }
                            onClick={() =>
                              reference.fileId &&
                              void throttledDownloadReference(reference.fileId)
                            }
                            aria-label={`${t("downloadReference")}: ${display.fileName}`}
                            title={
                              reference.fileId
                                ? t("downloadReference")
                                : t("downloadReferenceFailed")
                            }
                            className="group/reference block w-full rounded-2xl border border-slate-200/80 bg-white/75 px-4 py-3 text-left text-base leading-relaxed text-slate-600 transition-[border-color,background-color,box-shadow] duration-200 enabled:hover:border-blue-300 enabled:hover:bg-white enabled:hover:shadow-md enabled:active:bg-blue-50/60 disabled:cursor-default"
                          >
                            <div className="break-words font-semibold text-slate-700">
                              {display.uploaderLabel}
                              {display.fileName}
                              {display.locationLabel && (
                                <span className="font-normal text-slate-400">
                                  {` · ${display.locationLabel}`}
                                </span>
                              )}
                            </div>
                            {display.snippet && (
                              <p className="mt-2 break-words text-slate-500">
                                {display.snippet}
                              </p>
                            )}
                            {downloadErrorFileId === reference.fileId && (
                              <span
                                role="alert"
                                className="mt-1 block text-rose-600"
                              >
                                {t("downloadReferenceFailed")}
                              </span>
                            )}
                          </button>
                        );
                      })}
                    </section>
                  )}
                {message.timestamp !== undefined && !message.pending && (
                  <div
                    className={`mt-2 px-1 text-[13px] font-medium text-slate-400 ${
                      message.role === "user" ? "text-right" : "text-left"
                    }`}
                  >
                    {formatMessageTime(message.timestamp)}
                  </div>
                )}
                {/* 复制按钮：AI右下，User左下 */}
                <button
                  type="button"
                  aria-label={t("copy")}
                  title={
                    copiedMessageId === message.id ? t("copied") : t("copy")
                  }
                  onClick={() => void copyMessage(message.content, message.id)}
                  className={`absolute bottom-1 flex h-8 w-8 items-center justify-center rounded-xl border border-slate-200/80 bg-white text-slate-400 opacity-0 shadow-sm transition-all duration-150 hover:-translate-y-0.5 hover:text-blue-600 group-hover:opacity-100 focus-visible:opacity-100 ${
                    message.role === "user" ? "-left-10" : "-right-10"
                  }`}
                >
                  {copiedMessageId === message.id ? (
                    <Icon name="check" className="h-4 w-4" />
                  ) : (
                    <Icon name="copy" className="h-4 w-4" />
                  )}
                </button>
              </div>
            </div>
          ))}
        </section>
      )}

      {messages.length > 0 && isUserScrollUp && (
        <button
          type="button"
          aria-label={t("scrollToBottomAria")}
          title={t("scrollToBottom")}
          onClick={scrollToBottom}
          className="fixed bottom-32 right-7 z-10 flex h-11 w-11 items-center justify-center rounded-2xl border border-slate-200 bg-white/90 text-slate-600 shadow-lg shadow-slate-900/10 backdrop-blur transition duration-200 hover:-translate-y-1 hover:text-blue-600 hover:shadow-xl"
        >
          <Icon name="arrowDown" className="h-5 w-5" />
        </button>
      )}

      {/* ===== 底部输入区域 ===== */}
      <section
        className={`flex w-full flex-col items-center px-4 pb-12 sm:px-7 ${
          messages.length === 0 ? "flex-1 justify-center" : "pt-4"
        }`}
      >
        <div
          className={`w-full ${messages.length === 0 ? "max-w-[720px]" : "max-w-[800px]"}`}
        >
          <div className="flex items-end gap-3 rounded-[26px] border border-slate-200/90 bg-white/90 px-4 py-3 shadow-[0_14px_45px_-28px_rgba(15,23,42,0.38)] backdrop-blur-xl transition-all duration-200 focus-within:border-blue-300 focus-within:bg-white focus-within:shadow-[0_18px_55px_-28px_rgba(37,99,235,0.38)] sm:px-5">
            <textarea
              ref={composerInputRef}
              className="min-h-8 max-h-[200px] flex-1 resize-none overflow-y-hidden border-0 bg-transparent py-1 text-[15px] leading-6 text-slate-800 outline-0 placeholder:text-slate-400"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  throttledSend();
                }
              }}
              placeholder={t("input.placeholder")}
              disabled={sending}
              rows={1}
            />
            <button
              type="button"
              onClick={() => setReason(!reason)}
              aria-label={t("reasonToggle")}
              aria-pressed={reason}
              title={t("reasonToggle")}
              className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl transition duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400 focus-visible:ring-offset-2 ${
                reason
                  ? "bg-blue-50 text-blue-600 ring-1 ring-blue-200 hover:bg-blue-100"
                  : "text-slate-400 hover:bg-slate-100 hover:text-slate-600"
              }`}
            >
              <Icon name="brain" className="h-[19px] w-[19px]" />
            </button>
            {sending ? (
              <button
                type="button"
                onClick={() => abortStream()}
                aria-label="取消发送"
                className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-rose-500 text-white shadow-sm shadow-rose-500/20 transition-all hover:bg-rose-600 active:scale-95"
              >
                <Icon name="stop" className="h-4 w-4" />
              </button>
            ) : (
              <button
                type="button"
                onClick={() => void throttledSend()}
                aria-label={t("input.sendAria")}
                disabled={!input.trim()}
                className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-blue-600 to-indigo-600 text-white shadow-sm shadow-blue-600/20 transition-all enabled:hover:-translate-y-0.5 enabled:hover:shadow-md enabled:active:scale-95 disabled:cursor-default disabled:transform-none disabled:transition-none disabled:bg-slate-200 disabled:bg-none disabled:text-slate-400 disabled:shadow-none"
              >
                <Icon name="arrowUp" className="h-[18px] w-[18px]" />
              </button>
            )}
          </div>
        </div>
      </section>
    </main>
  );
};
