import { useTranslation } from "@ming/i18n";
import type { ChatReference } from "../api";
import type { ChatReferenceDisplay } from "./types";

/** 将服务端引用转换为 UI 展示字段，避免 UI 层包含定位业务规则。 */
export function useChatReferenceDisplayHook() {
  const { t } = useTranslation("chat-chatroom");

  const formatReference = (reference: ChatReference): ChatReferenceDisplay => {
    const location = reference.location;
    const locationParts: string[] = [];

    if (location?.sheetName) {
      locationParts.push(
        t("referenceLocation.sheet", { sheetName: location.sheetName }),
      );
    }

    if (location?.path) {
      locationParts.push(location.path);
    } else if (location && typeof location.start === "number") {
      const start =
        location.type === "slide" || location.type === "row"
          ? location.start + 1
          : location.start;
      switch (location.type) {
        case "page":
          locationParts.push(t("referenceLocation.page", { start }));
          break;
        case "row":
          locationParts.push(t("referenceLocation.row", { start }));
          break;
        case "slide":
          locationParts.push(t("referenceLocation.slide", { start }));
          break;
        case "line":
          locationParts.push(t("referenceLocation.line", { start }));
          break;
        default:
          locationParts.push(`${location.type} ${start}`);
      }
    }

    return {
      uploaderLabel: reference.uploader
        ? `${reference.uploader.userId}-${reference.uploader.name}: `
        : "",
      fileName: reference.fileName,
      locationLabel: locationParts.join(" · "),
      snippet: reference.snippet,
    };
  };

  return { formatReference };
}
