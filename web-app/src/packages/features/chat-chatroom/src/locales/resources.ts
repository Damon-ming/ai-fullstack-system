export interface ChatChatroomResources {
  reasoning: string;
  generatingAnswer: string;
  generatingAnswerAria: string;
  reasoningProcess: string;
  reasonToggle: string;
  copy: string;
  copied: string;
  references: string;
  downloadReference: string;
  downloadingReference: string;
  downloadReferenceFailed: string;
  referenceLocation: {
    page: "第 {{start}} 页";
    row: "第 {{start}} 行";
    slide: "第 {{start}} 张幻灯片";
    line: "第 {{start}} 行";
    sheet: "工作表 {{sheetName}}";
  };
  scrollToBottom: string;
  scrollToBottomAria: string;
  welcome: {
    title: string;
    subtitle: string;
  };
  input: {
    placeholder: string;
    send: string;
    sendAria: string;
  };
  error: {
    streamFailed: string;
    sendFailed: string;
    network: string;
  };
}
