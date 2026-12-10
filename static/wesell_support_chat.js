(() => {
    const dialog = document.getElementById("ws-chat");
    if (!dialog || typeof dialog.showModal !== "function") return;
    const launcher = document.getElementById("ws-chat-launcher");
    const sideButton = document.getElementById("ws-chat-open");
    const form = dialog.querySelector("form");
    const input = form.elements.question;
    const transcript = document.getElementById("ws-chat-log");
    const status = document.getElementById("ws-chat-state");
    const topicButtons = Array.from(dialog.querySelectorAll("[data-topic]"));
    const sendButtons = [form.querySelector("[type=submit]"), ...topicButtons];
    const sourceNames = {ai: "AI assistant", guide: "Guided help", status: "WE-SELL"};
    let history = [];
    let busy = false;

    function addMessage(message, source) {
        const bubble = document.createElement("p");
        if (source) {
            const author = document.createElement("span");
            author.className = "ws-chat-author";
            author.textContent = sourceNames[source] || "WE-SELL";
            bubble.append(author);
        } else {
            bubble.className = "ws-chat-question";
        }
        bubble.append(document.createTextNode(message));
        transcript.append(bubble);
        transcript.scrollTop = transcript.scrollHeight;
    }

    function setBusy(value) {
        busy = value;
        for (const button of sendButtons) button.disabled = value;
        status.textContent = value ? "Finding an answer…" : "";
    }

    async function send(question, topic = "") {
        if (busy || !question.trim()) return;
        const data = new URLSearchParams({
            csrf: form.elements.csrf.value,
            question,
            topic,
            mode: dialog.dataset.mode,
            history: JSON.stringify(history),
        });
        addMessage(question);
        setBusy(true);
        try {
            const response = await fetch(dialog.dataset.url, {
                method: "POST",
                mode: "same-origin",
                credentials: "same-origin",
                body: data,
            });
            const result = await response.json();
            if (typeof result.message !== "string") throw new Error("Invalid reply");
            if (result.source === "ai") {
                history = [...history, {role: "user", content: question},
                    {role: "assistant", content: result.message}].slice(-4);
            }
            addMessage(result.message, result.source);
        } catch {
            addMessage("Chat is unavailable. Reload the Support page to retry, or use Contact support.", "status");
        } finally {
            setBusy(false);
        }
    }

    function openChat() {
        if (dialog.open) return;
        dialog.showModal();
        // Keep the mobile keyboard closed until the visitor chooses to type.
        dialog.querySelector(".ws-chat-close").focus();
    }
    launcher.hidden = false;
    launcher.addEventListener("click", openChat);
    if (sideButton) {
        sideButton.hidden = false;
        sideButton.addEventListener("click", openChat);
    }
    dialog.querySelector(".ws-chat-close").addEventListener("click", () => dialog.close());
    dialog.querySelector(".ws-chat-contact").addEventListener("click", () => {
        dialog.close();
        const supportForm = document.getElementById("ws-support-request");
        if (supportForm) supportForm.focus({preventScroll: true});
    });
    for (const button of topicButtons) {
        button.addEventListener("click", () => send(button.textContent.trim(), button.dataset.topic));
    }
    form.addEventListener("submit", (event) => {
        event.preventDefault();
        const question = input.value.trim();
        if (!question || busy) return;
        input.value = "";
        send(question);
    });

    function openLinkedChat() {
        if (sideButton && window.location.hash === "#ws-chat-open") openChat();
    }

    window.addEventListener("hashchange", openLinkedChat);
    openLinkedChat();
})();
