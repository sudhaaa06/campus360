/**
 * Campus360 Phase 8 AI Assistant Frontend Controller.
 * Zero API keys stored client-side; communicates strictly with authenticated Django endpoints.
 */
(function () {
  function getCsrfToken() {
    const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : "";
  }

  function createIcon(name, cls) {
    const i = document.createElement("i");
    i.setAttribute("data-lucide", name);
    if (cls) i.className = cls;
    return i;
  }

  function refreshIcons() {
    if (window.lucide && typeof window.lucide.createIcons === "function") {
      window.lucide.createIcons();
    }
  }

  function buildMessageBubble(msg) {
    const isUser = msg.role === "USER";
    const wrapper = document.createElement("div");
    wrapper.className = isUser ? "flex justify-end" : "flex justify-start";

    const card = document.createElement("div");
    card.className = isUser
      ? "max-w-[85%] rounded-2xl rounded-br-sm bg-[#4F46E5] px-3.5 py-2.5 text-white shadow-sm"
      : "max-w-[90%] rounded-2xl rounded-bl-sm border border-slate-200 bg-white px-3.5 py-2.5 text-slate-800 shadow-sm dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100";

    const body = document.createElement("div");
    body.className = "whitespace-pre-wrap break-words text-xs sm:text-[13px] leading-relaxed";
    body.textContent = msg.content || "";
    card.appendChild(body);

    if (!isUser && Array.isArray(msg.citations) && msg.citations.length > 0) {
      const citeBox = document.createElement("div");
      citeBox.className = "mt-2 flex flex-wrap gap-1 border-t border-slate-100 pt-2 dark:border-slate-800";
      msg.citations.slice(0, 3).forEach((c) => {
        const badge = document.createElement("span");
        badge.className =
          "inline-flex items-center gap-1 rounded-md bg-indigo-50 px-2 py-0.5 text-[11px] font-medium text-[#4F46E5] dark:bg-indigo-950/60 dark:text-indigo-300";
        badge.textContent = `${c.document_title} (p.${c.page_number})`;
        citeBox.appendChild(badge);
      });
      card.appendChild(citeBox);
    }

    if (!isUser) {
      const footer = document.createElement("div");
      footer.className = "mt-1.5 flex items-center justify-between gap-2 text-[10px] text-slate-400";

      const modeTag = document.createElement("span");
      modeTag.textContent = msg.used_gemini ? "Gemini + Campus360 Data" : "Campus360 Verified";
      footer.appendChild(modeTag);

      const copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.className = "inline-flex items-center gap-1 rounded px-1.5 py-0.5 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800 dark:hover:text-slate-200";
      copyBtn.appendChild(createIcon("copy", "h-3 w-3"));
      const copyLabel = document.createElement("span");
      copyLabel.textContent = "Copy";
      copyBtn.appendChild(copyLabel);
      copyBtn.addEventListener("click", async () => {
        try {
          await navigator.clipboard.writeText(msg.content || "");
          copyLabel.textContent = "Copied";
          setTimeout(() => {
            copyLabel.textContent = "Copy";
          }, 1500);
        } catch (_e) {
          copyLabel.textContent = "Error";
        }
      });
      footer.appendChild(copyBtn);
      card.appendChild(footer);
    }

    wrapper.appendChild(card);
    return wrapper;
  }

  function buildTypingNode() {
    const wrapper = document.createElement("div");
    wrapper.className = "flex justify-start";
    wrapper.setAttribute("data-typing-indicator", "true");

    const bubble = document.createElement("div");
    bubble.className =
      "inline-flex items-center gap-2 rounded-2xl rounded-bl-sm border border-slate-200 bg-white px-3.5 py-2.5 text-xs text-slate-500 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300";
    bubble.textContent = "Thinking...";
    wrapper.appendChild(bubble);
    return wrapper;
  }

  function initChatContainer(cfg) {
    const root = document.getElementById(cfg.rootId);
    if (!root) return null;

    const historyUrl = root.dataset.historyUrl;
    const askUrl = root.dataset.askUrl;
    const clearUrl = root.dataset.clearUrl;
    const messagesEl = document.getElementById(cfg.messagesId);
    const suggestionsEl = document.getElementById(cfg.suggestionsId);
    const formEl = document.getElementById(cfg.formId);
    const inputEl = document.getElementById(cfg.inputId);
    const sendBtn = document.getElementById(cfg.sendId);
    const clearBtn = document.getElementById(cfg.clearId);

    let sessionId = root.dataset.sessionId || "";
    let historyLoaded = false;

    function scrollBottom() {
      if (messagesEl) {
        messagesEl.scrollTop = messagesEl.scrollHeight;
      }
    }

    function renderSuggestions(list) {
      if (!suggestionsEl || !Array.isArray(list)) return;
      suggestionsEl.innerHTML = "";
      list.slice(0, cfg.maxSuggestions || 6).forEach((q) => {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className =
          "shrink-0 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] font-medium text-slate-700 transition hover:border-[#4F46E5] hover:text-[#4F46E5] dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300";
        chip.textContent = q;
        chip.addEventListener("click", () => {
          sendQuestion(q);
        });
        suggestionsEl.appendChild(chip);
      });
    }

    async function loadHistory() {
      if (!historyUrl || historyLoaded) return;
      try {
        const res = await fetch(historyUrl, { credentials: "same-origin" });
        if (!res.ok) return;
        const data = await res.json();
        sessionId = data.session_id || sessionId;
        if (messagesEl && Array.isArray(data.messages) && data.messages.length > 0) {
          messagesEl.innerHTML = "";
          data.messages.forEach((m) => messagesEl.appendChild(buildMessageBubble(m)));
          refreshIcons();
          scrollBottom();
        }
        if (data.suggested_questions) {
          renderSuggestions(data.suggested_questions);
        }
        historyLoaded = true;
      } catch (_err) {
        // Silent failure preserves static prompt card
      }
    }

    async function sendQuestion(text) {
      const q = (text || "").trim();
      if (!q || !askUrl) return;

      if (inputEl) inputEl.value = "";
      if (sendBtn) sendBtn.disabled = true;

      if (messagesEl) {
        messagesEl.appendChild(buildMessageBubble({ role: "USER", content: q }));
        const typing = buildTypingNode();
        messagesEl.appendChild(typing);
        scrollBottom();
      }

      try {
        const res = await fetch(askUrl, {
          method: "POST",
          credentials: "same-origin",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": getCsrfToken(),
          },
          body: JSON.stringify({ question: q, session_id: sessionId }),
        });
        const data = await res.json();
        if (messagesEl) {
          const typingNode = messagesEl.querySelector('[data-typing-indicator="true"]');
          if (typingNode) typingNode.remove();
        }
        if (!res.ok) {
          messagesEl.appendChild(
            buildMessageBubble({
              role: "ASSISTANT",
              content: data.error || "Unable to complete request right now. Please try again.",
            })
          );
        } else {
          sessionId = data.session_id || sessionId;
          messagesEl.appendChild(
            buildMessageBubble({
              role: "ASSISTANT",
              content: data.answer,
              citations: data.citations || [],
              used_gemini: Boolean(data.used_gemini),
            })
          );
        }
      } catch (_err) {
        if (messagesEl) {
          const typingNode = messagesEl.querySelector('[data-typing-indicator="true"]');
          if (typingNode) typingNode.remove();
          messagesEl.appendChild(
            buildMessageBubble({
              role: "ASSISTANT",
              content: "Network timeout or server unavailable. Please retry shortly.",
            })
          );
        }
      } finally {
        if (sendBtn) sendBtn.disabled = false;
        refreshIcons();
        scrollBottom();
        if (inputEl) inputEl.focus();
      }
    }

    async function clearConversation() {
      if (!clearUrl) return;
      try {
        const res = await fetch(clearUrl, {
          method: "POST",
          credentials: "same-origin",
          headers: { "X-CSRFToken": getCsrfToken() },
        });
        if (!res.ok) return;
        const data = await res.json();
        sessionId = data.session_id || "";
        if (messagesEl) {
          messagesEl.innerHTML = "";
          messagesEl.appendChild(
            buildMessageBubble({
              role: "ASSISTANT",
              content: "Conversation cleared. Ask any question about your academics, attendance, timetable, fees, placements, or college documents.",
            })
          );
        }
        refreshIcons();
      } catch (_err) {
        // ignore
      }
    }

    if (formEl) {
      formEl.addEventListener("submit", (e) => {
        e.preventDefault();
        sendQuestion(inputEl ? inputEl.value : "");
      });
    }
    if (clearBtn) {
      clearBtn.addEventListener("click", clearConversation);
    }

    return { loadHistory, sendQuestion };
  }

  document.addEventListener("DOMContentLoaded", () => {
    const floatingController = initChatContainer({
      rootId: "c360-ai-widget",
      messagesId: "c360-ai-messages",
      suggestionsId: "c360-ai-suggestions",
      formId: "c360-ai-form",
      inputId: "c360-ai-input",
      sendId: "c360-ai-send",
      clearId: "c360-ai-clear",
      maxSuggestions: 6,
    });

    const toggleBtn = document.getElementById("c360-ai-toggle");
    const closeBtn = document.getElementById("c360-ai-close");
    const panelEl = document.getElementById("c360-ai-panel");

    if (toggleBtn && panelEl) {
      toggleBtn.addEventListener("click", () => {
        const isHidden = panelEl.classList.contains("hidden");
        panelEl.classList.toggle("hidden", !isHidden);
        toggleBtn.setAttribute("aria-expanded", String(isHidden));
        if (isHidden && floatingController) {
          floatingController.loadHistory();
          const input = document.getElementById("c360-ai-input");
          if (input) input.focus();
        }
        refreshIcons();
      });
    }
    if (closeBtn && panelEl && toggleBtn) {
      closeBtn.addEventListener("click", () => {
        panelEl.classList.add("hidden");
        toggleBtn.setAttribute("aria-expanded", "false");
      });
    }

    // Initialize full-page workspace chat if present
    const workspaceController = initChatContainer({
      rootId: "c360-ai-workspace-chat",
      messagesId: "c360-ws-messages",
      suggestionsId: "c360-ws-suggestions",
      formId: "c360-ws-form",
      inputId: "c360-ws-input",
      sendId: "c360-ws-send",
      clearId: "c360-ws-clear",
      maxSuggestions: 8,
    });
    if (workspaceController) {
      workspaceController.loadHistory();
    }
  });
})();
