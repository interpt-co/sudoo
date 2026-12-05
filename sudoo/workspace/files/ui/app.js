// Sudoo Workspace — Resizable panels, layout switching, fullscreen, Claude output stream, prompt

(function () {
    "use strict";

    const host = window.location.hostname;

    // --- Base path for API calls ---
    // When loaded through the platform proxy iframe the pathname looks like
    // /api/sessions/{id}/proxy/ — all fetch/WS calls must go through that
    // base so the platform backend proxies them to the workspace pod.
    // When loaded directly (dev), pathname is "/" and BASE_PATH is empty.
    const _pathMatch = location.pathname.match(/^(\/api\/sessions\/[^/]+\/proxy)\/?/);
    const BASE_PATH = _pathMatch ? _pathMatch[1] : "";

    // --- Auth token (injected by prompt_server.py into index.html meta tag) ---
    const tokenMeta = document.querySelector('meta[name="workspace-token"]');
    const AUTH_TOKEN = tokenMeta ? tokenMeta.content : "";

    function authHeaders(extra) {
        const headers = extra || {};
        if (AUTH_TOKEN) headers["Authorization"] = "Bearer " + AUTH_TOKEN;
        return headers;
    }

    function authQueryString(url) {
        if (!AUTH_TOKEN) return url;
        const sep = url.includes("?") ? "&" : "?";
        return url + sep + "token=" + encodeURIComponent(AUTH_TOKEN);
    }

    // --- Readiness tracking ---
    const readiness = { sudoo: false, screencast: false };
    const statusDot = document.querySelector(".status-dot");
    const statusText = document.getElementById("status-text");

    function markReady(service) {
        if (readiness[service]) return;
        readiness[service] = true;
        updateStatus();
    }

    function updateStatus() {
        const ready = Object.values(readiness);
        const count = ready.filter(Boolean).length;
        const total = ready.length;
        if (count === total) {
            statusDot.classList.remove("loading");
            statusText.textContent = "Ready";
        } else {
            statusDot.classList.add("loading");
            const pending = Object.entries(readiness)
                .filter(([, v]) => !v)
                .map(([k]) => k.charAt(0).toUpperCase() + k.slice(1));
            statusText.textContent = `Waiting: ${pending.join(", ")}`;
        }
    }

    // --- Set iframe sources ---
    document.getElementById("files-frame").src = AUTH_TOKEN
        ? `${BASE_PATH}/file-explorer.html?token=${encodeURIComponent(AUTH_TOKEN)}`
        : `${BASE_PATH}/file-explorer.html`;

    // --- DOM refs ---
    const workspace = document.getElementById("workspace");
    const handle1 = document.getElementById("handle-1");
    const handle2 = document.getElementById("handle-2");
    const layoutBtn = document.getElementById("layout-toggle");
    const layoutLabel = layoutBtn.querySelector(".layout-label");
    const layoutIcon = layoutBtn.querySelector(".layout-icon");
    const claudeOutput = document.getElementById("claude-output");

    // --- Browser panel ---
    const screencastCanvas = document.getElementById("screencast-canvas");
    const screencastPlaceholder = document.getElementById("screencast-placeholder");
    let screencastConnected = false;

    // --- Screencast WebSocket client ---
    const ctx = screencastCanvas.getContext("2d");
    let screencastRendering = false; // Prevent frame pile-up

    function connectScreencast() {
        var scProtocol = location.protocol === "https:" ? "wss:" : "ws:";
        // Through proxy: /api/sessions/{id}/proxy/ws routes to workspace /ws (screencast relay)
        // Direct: ws://host:6080
        var scUrl = BASE_PATH
            ? scProtocol + "//" + location.host + BASE_PATH + "/ws" +
              (AUTH_TOKEN ? "?token=" + encodeURIComponent(AUTH_TOKEN) : "")
            : "ws://" + host + ":6080";
        const ws = new WebSocket(scUrl);

        ws.onmessage = (event) => {
            try {
                const msg = JSON.parse(event.data);
                if (msg.type === "frame") {
                    if (!screencastConnected) {
                        screencastConnected = true;
                        markReady("screencast");
                        screencastCanvas.style.display = "block";
                        if (screencastPlaceholder) screencastPlaceholder.style.display = "none";
                    }
                    if (screencastRendering) return;
                    screencastRendering = true;

                    const img = new Image();
                    img.onload = () => {
                        if (screencastCanvas.width !== msg.width || screencastCanvas.height !== msg.height) {
                            screencastCanvas.width = msg.width;
                            screencastCanvas.height = msg.height;
                        }
                        ctx.drawImage(img, 0, 0);
                        screencastRendering = false;
                    };
                    img.onerror = () => { screencastRendering = false; };
                    img.src = "data:image/jpeg;base64," + msg.data;
                }
            } catch (e) {
                screencastRendering = false;
            }
        };

        ws.onclose = () => {
            screencastConnected = false;
            setTimeout(connectScreencast, 3000);
        };

        ws.onerror = () => {
            ws.close();
        };
    }

    connectScreencast();

    // --- Layout Manager ---
    const LAYOUTS = ["wide", "tall", "single"];
    const LAYOUT_LABELS = { wide: "Wide", tall: "Tall", single: "Single" };
    const LAYOUT_ICONS = { wide: "\u25A7", tall: "\u25EB", single: "\u25A3" };
    let currentLayout = 0;

    function applyLayout(index) {
        currentLayout = index;
        const name = LAYOUTS[index];

        LAYOUTS.forEach((l) => workspace.classList.remove(`layout-${l}`));
        workspace.classList.add(`layout-${name}`);

        layoutLabel.textContent = LAYOUT_LABELS[name];
        layoutIcon.textContent = LAYOUT_ICONS[name];

        workspace.style.removeProperty("--col-1");
        workspace.style.removeProperty("--col-2");
        workspace.style.removeProperty("--row-1");
        workspace.style.removeProperty("--row-2");

        handle1.classList.remove("vertical", "horizontal");
        handle2.classList.remove("vertical", "horizontal");

        if (name === "wide") {
            handle1.classList.add("vertical");
            handle2.classList.add("horizontal");
        } else if (name === "tall") {
            handle1.classList.add("horizontal");
            handle2.classList.add("vertical");
        }

        if (name === "single") {
            setSingleActivePanel("claude");
        }

        document.querySelectorAll(".panel.fullscreen").forEach((p) => {
            p.classList.remove("fullscreen");
        });
    }

    layoutBtn.addEventListener("click", () => {
        applyLayout((currentLayout + 1) % LAYOUTS.length);
    });

    // --- Single-mode tab switching ---
    const singleTabs = document.querySelectorAll(".single-tab");

    function setSingleActivePanel(panelName) {
        document.querySelectorAll(".panel").forEach((p) => {
            p.classList.toggle("single-active", p.dataset.panel === panelName);
        });
        singleTabs.forEach((t) => {
            t.classList.toggle("active", t.dataset.target === panelName);
        });
    }

    singleTabs.forEach((tab) => {
        tab.addEventListener("click", () => setSingleActivePanel(tab.dataset.target));
    });

    // --- Fullscreen Manager ---
    document.querySelectorAll(".btn-fullscreen").forEach((btn) => {
        btn.addEventListener("click", () => {
            btn.closest(".panel").classList.toggle("fullscreen");
        });
    });

    document.addEventListener("keydown", (e) => {
        if (e.key === "Escape") {
            const fs = document.querySelector(".panel.fullscreen");
            if (fs) fs.classList.remove("fullscreen");
        }
    });

    // --- Resize Manager ---
    let dragging = null;

    function getResizeConfig(handle) {
        const layout = LAYOUTS[currentLayout];
        const rect = workspace.getBoundingClientRect();

        if (layout === "wide") {
            if (handle === handle1) {
                return { axis: "x", total: rect.width, prop1: "--col-1", prop2: "--col-2" };
            } else {
                return { axis: "y", total: rect.height, prop1: "--row-1", prop2: "--row-2" };
            }
        } else if (layout === "tall") {
            if (handle === handle1) {
                return { axis: "y", total: rect.height, prop1: "--row-1", prop2: "--row-2" };
            } else {
                return { axis: "x", total: rect.width, prop1: "--col-1", prop2: "--col-2" };
            }
        }
        return null;
    }

    function getCurrentSizes(config) {
        const handleTotal = 6;
        const available = config.total - handleTotal;
        const computed = window.getComputedStyle(workspace);
        const tracks = (config.axis === "x"
            ? computed.gridTemplateColumns
            : computed.gridTemplateRows
        ).split(/\s+/).map(parseFloat);

        return {
            size1: tracks[0] || available / 2,
            size2: tracks[2] || available / 2,
            available,
        };
    }

    function onHandleMouseDown(e) {
        const handle = e.currentTarget;
        if (LAYOUTS[currentLayout] === "single") return;

        const config = getResizeConfig(handle);
        if (!config) return;

        const sizes = getCurrentSizes(config);

        dragging = {
            handle,
            axis: config.axis,
            startPos: config.axis === "x" ? e.clientX : e.clientY,
            startSize1: sizes.size1,
            startSize2: sizes.size2,
            available: sizes.available,
            prop1: config.prop1,
            prop2: config.prop2,
        };

        handle.classList.add("active");
        document.body.classList.add("dragging");
        document.body.style.cursor = config.axis === "x" ? "col-resize" : "row-resize";
        e.preventDefault();
    }

    function onMouseMove(e) {
        if (!dragging) return;
        const pos = dragging.axis === "x" ? e.clientX : e.clientY;
        const delta = pos - dragging.startPos;
        let s1 = dragging.startSize1 + delta;
        let s2 = dragging.startSize2 - delta;
        const min = dragging.available * 0.15;
        if (s1 < min) { s1 = min; s2 = dragging.available - min; }
        else if (s2 < min) { s2 = min; s1 = dragging.available - min; }
        workspace.style.setProperty(dragging.prop1, s1 + "px");
        workspace.style.setProperty(dragging.prop2, s2 + "px");
    }

    function onMouseUp() {
        if (!dragging) return;
        dragging.handle.classList.remove("active");
        document.body.classList.remove("dragging");
        document.body.style.cursor = "";
        dragging = null;
    }

    handle1.addEventListener("mousedown", onHandleMouseDown);
    handle2.addEventListener("mousedown", onHandleMouseDown);
    document.addEventListener("mousemove", onMouseMove);
    document.addEventListener("mouseup", onMouseUp);

    // --- Agent WebSocket stream (structured events) ---
    const claudePlaceholder = document.getElementById("claude-placeholder");
    const agentStatusIndicator = document.getElementById("agent-status-indicator");
    let currentTextEl = null;
    let currentTextContent = "";
    let lastToolUseEl = null; // Track current tool-use block for pairing call+result
    let isReplayDone = false;
    let agentWs = null;

    function escapeHtml(text) {
        var el = document.createElement("span");
        el.textContent = text;
        return el.innerHTML;
    }

    function createEventEl(className) {
        var el = document.createElement("div");
        el.className = "agent-event " + className;
        claudeOutput.appendChild(el);
        return el;
    }

    function autoScroll() {
        var atBottom = claudeOutput.scrollHeight - claudeOutput.scrollTop <= claudeOutput.clientHeight + 50;
        if (atBottom) {
            claudeOutput.scrollTop = claudeOutput.scrollHeight;
        }
    }

    function formatToolSummary(name, input) {
        var keys = Object.keys(input);
        if (keys.length === 0) return name;
        // Pick the most descriptive field for a one-liner
        var desc = input.command || input.pattern || input.file_path || input.path || input.query || input.description || input.prompt || "";
        if (!desc && keys.length === 1) desc = String(input[keys[0]]);
        if (!desc) desc = keys[0] + "=" + String(input[keys[0]]);
        desc = String(desc);
        if (desc.length > 90) desc = desc.substring(0, 90) + "\u2026";
        return name + " \u2014 " + desc;
    }

    function formatToolInputFull(input) {
        var keys = Object.keys(input);
        if (keys.length === 0) return "";
        return keys.map(function (k) {
            return k + ": " + String(input[k]);
        }).join("\n");
    }

    function updateStatusIndicator(value) {
        var labels = {
            starting: "\u25CF Starting",
            running: "\u25CF Working",
            tool_running: "\u25CF Running tool",
            waiting_user: "\u25CF Waiting for input",
            idle: "",
            complete: "\u2713 Complete",
            failed: "\u2717 Failed",
            budget_exceeded: "\u2717 Budget exceeded",
            interrupted: "\u25A0 Interrupted",
        };
        agentStatusIndicator.textContent = labels[value] || "";
        agentStatusIndicator.dataset.status = value || "";
    }

    function renderAgentEvent(event) {
        switch (event.type) {
            case "text_delta": {
                lastToolUseEl = null;
                if (!currentTextEl) {
                    currentTextEl = createEventEl("agent-text");
                    currentTextContent = "";
                }
                currentTextContent += event.content;
                currentTextEl.textContent = currentTextContent;
                autoScroll();
                break;
            }
            case "text_block": {
                lastToolUseEl = null;
                if (currentTextEl) {
                    currentTextEl.textContent = event.content;
                } else {
                    var el = createEventEl("agent-text");
                    el.textContent = event.content;
                }
                currentTextEl = null;
                currentTextContent = "";
                autoScroll();
                break;
            }
            case "tool_call": {
                currentTextEl = null;
                currentTextContent = "";
                var el = createEventEl("tool-use");
                var summary = formatToolSummary(event.name, event.input || {});
                var header = document.createElement("div");
                header.className = "tool-use-header";
                header.innerHTML = '<span class="tool-use-icon">\u2699</span> ' +
                    '<span class="tool-use-summary">' + escapeHtml(summary) + '</span>' +
                    '<span class="tool-use-status pending">\u2026</span>';
                el.appendChild(header);
                // Hidden detail section
                var detail = document.createElement("div");
                detail.className = "tool-use-detail";
                detail.style.display = "none";
                var inputText = formatToolInputFull(event.input || {});
                if (inputText) {
                    var inputPre = document.createElement("pre");
                    inputPre.className = "tool-use-input";
                    inputPre.textContent = inputText;
                    detail.appendChild(inputPre);
                }
                el.appendChild(detail);
                // Click to toggle detail
                header.addEventListener("click", function () {
                    var d = el.querySelector(".tool-use-detail");
                    if (d) d.style.display = d.style.display === "none" ? "block" : "none";
                    el.classList.toggle("expanded");
                });
                el._toolName = event.name;
                lastToolUseEl = el;
                autoScroll();
                break;
            }
            case "tool_result": {
                var target = lastToolUseEl;
                if (target) {
                    // Update the status badge
                    var badge = target.querySelector(".tool-use-status");
                    if (badge) {
                        badge.className = "tool-use-status " + (event.is_error ? "error" : "success");
                        var elapsed = event.elapsed_ms ? " " + (event.elapsed_ms / 1000).toFixed(1) + "s" : "";
                        badge.textContent = (event.is_error ? "\u2717" : "\u2713") + elapsed;
                    }
                    if (event.is_error) target.classList.add("has-error");
                    // Append output to detail section
                    var detail = target.querySelector(".tool-use-detail");
                    var output = event.output || "";
                    if (output && detail) {
                        var pre = document.createElement("pre");
                        pre.className = "tool-use-output";
                        pre.textContent = output.length > 2000 ? output.substring(0, 2000) + "\u2026" : output;
                        detail.appendChild(pre);
                    }
                    lastToolUseEl = null;
                } else {
                    // Orphan result — render standalone
                    var el = createEventEl("tool-use");
                    var header = document.createElement("div");
                    header.className = "tool-use-header";
                    var elapsed = event.elapsed_ms ? " " + (event.elapsed_ms / 1000).toFixed(1) + "s" : "";
                    header.innerHTML = '<span class="tool-use-icon">' + (event.is_error ? "\u2717" : "\u2713") + '</span> ' +
                        '<span class="tool-use-summary">' + escapeHtml(event.name) + '</span>' +
                        '<span class="tool-use-status ' + (event.is_error ? "error" : "success") + '">' +
                        (event.is_error ? "\u2717" : "\u2713") + elapsed + '</span>';
                    el.appendChild(header);
                    if (event.output) {
                        var detail = document.createElement("div");
                        detail.className = "tool-use-detail";
                        detail.style.display = "none";
                        var pre = document.createElement("pre");
                        pre.className = "tool-use-output";
                        var o = event.output;
                        pre.textContent = o.length > 2000 ? o.substring(0, 2000) + "\u2026" : o;
                        detail.appendChild(pre);
                        el.appendChild(detail);
                        header.addEventListener("click", function () {
                            detail.style.display = detail.style.display === "none" ? "block" : "none";
                            el.classList.toggle("expanded");
                        });
                    }
                }
                autoScroll();
                break;
            }
            case "thinking": {
                // Skip thinking from stream — too verbose.
                // Update status indicator to show the agent is thinking.
                updateStatusIndicator("running");
                break;
            }
            case "status": {
                // Show in panel bar indicator, not in the stream
                updateStatusIndicator(event.value);
                break;
            }
            case "error": {
                var el = createEventEl("agent-error");
                el.textContent = "Error: " + (event.message || "Unknown error");
                autoScroll();
                break;
            }
            case "user_prompt": {
                if (isReplayDone) {
                    showPromptUI({
                        request_id: event.id,
                        question: event.question,
                        prompt_type: event.prompt_type,
                        options: event.options || [],
                        default: "",
                    });
                }
                break;
            }
            case "subagent_start": {
                var el = createEventEl("agent-subagent");
                el.textContent = "\ud83e\udd16 Sub-agent: " + (event.task || event.context_key);
                autoScroll();
                break;
            }
            case "subagent_complete": {
                var el = createEventEl("agent-subagent complete");
                el.textContent = "\u2705 Sub-agent done: " + (event.context_key || "");
                autoScroll();
                break;
            }
            case "replay_done": {
                isReplayDone = true;
                break;
            }
            // Ignore: ping, usage, file_change
        }
    }

    function connectAgentWS() {
        var wsProtocol = location.protocol === "https:" ? "wss:" : "ws:";
        var wsUrl = wsProtocol + "//" + location.host + BASE_PATH + "/ws/agent" +
            (AUTH_TOKEN ? "?token=" + encodeURIComponent(AUTH_TOKEN) : "");
        agentWs = new WebSocket(wsUrl);

        agentWs.onopen = function () {
            // Clear previous events (history will be replayed on connect)
            claudeOutput.querySelectorAll(".agent-event").forEach(function (el) { el.remove(); });
            currentTextEl = null;
            currentTextContent = "";
            isReplayDone = false;
            if (claudePlaceholder && claudePlaceholder.parentNode) {
                claudePlaceholder.remove();
            }
            markReady("sudoo");
        };

        agentWs.onmessage = function (event) {
            try {
                var msg = JSON.parse(event.data);
                renderAgentEvent(msg);
            } catch (e) {
                // Ignore parse errors
            }
        };

        agentWs.onclose = function () {
            agentWs = null;
            setTimeout(connectAgentWS, 2000);
        };

        agentWs.onerror = function () {
            agentWs.close();
        };
    }

    connectAgentWS();

    // --- Interrupt button ---
    document.getElementById("btn-interrupt").addEventListener("click", async () => {
        try {
            await fetch(BASE_PATH + "/api/claude-interrupt", { method: "POST", headers: authHeaders() });
        } catch (err) {
            console.error("Interrupt failed:", err);
        }
    });

    // --- Prompt submission ---
    const form = document.getElementById("prompt-form");
    const input = document.getElementById("prompt-input");
    const sendBtn = document.getElementById("send-btn");

    form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const message = input.value.trim();
        if (!message) return;

        sendBtn.disabled = true;
        try {
            const resp = await fetch(BASE_PATH + "/api/prompt", {
                method: "POST",
                headers: authHeaders({ "Content-Type": "application/json" }),
                body: JSON.stringify({ message }),
            });
            if (resp.ok) {
                input.value = "";
            } else {
                const data = await resp.json();
                console.error("Prompt error:", data.error);
            }
        } catch (err) {
            console.error("Failed to send prompt:", err);
        } finally {
            sendBtn.disabled = false;
            input.focus();
        }
    });

    // --- User prompt UI (MCP tool → SSE → frontend → reply) ---
    let activePrompt = null;
    let savedInputValue = "";

    // User prompts are now received via the agent WebSocket (user_prompt events)

    function showPromptUI(prompt) {
        // Don't show if already showing this exact prompt
        if (activePrompt && activePrompt.request_id === prompt.request_id) return;

        // Save current input state
        savedInputValue = input.value;
        activePrompt = prompt;

        // Hide the normal prompt form
        form.style.display = "none";

        // Remove any existing prompt UI (and its keydown handler)
        dismissPromptUI(true);

        const container = document.createElement("div");
        container.className = "prompt-ui";

        // Question text
        const questionEl = document.createElement("div");
        questionEl.className = "prompt-question";
        questionEl.textContent = prompt.question;
        container.appendChild(questionEl);

        if (prompt.prompt_type === "confirm") {
            const btnGroup = document.createElement("div");
            btnGroup.className = "prompt-buttons";

            const yesBtn = document.createElement("button");
            yesBtn.type = "button";
            yesBtn.className = "prompt-btn prompt-btn--yes";
            yesBtn.textContent = "Yes";
            yesBtn.addEventListener("click", () => submitPromptResponse(prompt.request_id, "yes"));

            const noBtn = document.createElement("button");
            noBtn.type = "button";
            noBtn.className = "prompt-btn prompt-btn--no";
            noBtn.textContent = "No";
            noBtn.addEventListener("click", () => submitPromptResponse(prompt.request_id, "no"));

            const cancelBtn = createCancelBtn(prompt.request_id);

            btnGroup.appendChild(yesBtn);
            btnGroup.appendChild(noBtn);
            btnGroup.appendChild(cancelBtn);
            container.appendChild(btnGroup);

            // Focus default
            if (prompt.default === "no") {
                noBtn.focus();
            } else {
                yesBtn.focus();
            }
        } else if (prompt.prompt_type === "select" || prompt.prompt_type === "multiselect") {
            const isMulti = prompt.prompt_type === "multiselect";
            const selected = new Set();

            const optionsContainer = document.createElement("div");
            optionsContainer.className = "prompt-options";

            (prompt.options || []).forEach((opt, i) => {
                const btn = document.createElement("button");
                btn.type = "button";
                btn.className = "prompt-option";
                btn.dataset.index = i;
                btn.dataset.value = opt;
                const indicator = document.createElement("span");
                indicator.className = "prompt-option-indicator";
                indicator.textContent = isMulti ? "\u2610" : "\u25CB";
                btn.appendChild(indicator);
                btn.appendChild(document.createTextNode(" " + opt));

                btn.addEventListener("click", () => {
                    if (isMulti) {
                        if (selected.has(opt)) {
                            selected.delete(opt);
                            btn.classList.remove("selected");
                            indicator.textContent = "\u2610";
                        } else {
                            selected.add(opt);
                            btn.classList.add("selected");
                            indicator.textContent = "\u2611";
                        }
                    } else {
                        // Single select — deselect others
                        optionsContainer.querySelectorAll(".prompt-option").forEach((b) => {
                            b.classList.remove("selected");
                            b.querySelector(".prompt-option-indicator").textContent = "\u25CB";
                        });
                        selected.clear();
                        selected.add(opt);
                        btn.classList.add("selected");
                        indicator.textContent = "\u25CF";
                    }
                });

                // Pre-select default
                if (opt === prompt.default) {
                    btn.click();
                }

                optionsContainer.appendChild(btn);
            });

            container.appendChild(optionsContainer);

            const btnGroup = document.createElement("div");
            btnGroup.className = "prompt-buttons";

            const submitBtn = document.createElement("button");
            submitBtn.type = "button";
            submitBtn.className = "prompt-btn prompt-btn--submit";
            submitBtn.textContent = "Submit";
            submitBtn.addEventListener("click", () => {
                const value = isMulti ? Array.from(selected).join(", ") : Array.from(selected)[0] || "";
                submitPromptResponse(prompt.request_id, value);
            });

            const cancelBtn = createCancelBtn(prompt.request_id);

            btnGroup.appendChild(submitBtn);
            btnGroup.appendChild(cancelBtn);
            container.appendChild(btnGroup);
        } else if (prompt.prompt_type === "text") {
            const inputRow = document.createElement("div");
            inputRow.className = "prompt-text-row";

            const textInput = document.createElement("input");
            textInput.type = "text";
            textInput.className = "prompt-text-input";
            textInput.placeholder = "Type your answer...";
            textInput.value = prompt.default || "";

            textInput.addEventListener("keydown", (e) => {
                if (e.key === "Enter") {
                    e.preventDefault();
                    e.stopPropagation();
                    submitPromptResponse(prompt.request_id, textInput.value);
                } else if (e.key === "Escape") {
                    e.preventDefault();
                    e.stopPropagation();
                    cancelPrompt(prompt.request_id);
                }
            });

            const submitBtn = document.createElement("button");
            submitBtn.type = "button";
            submitBtn.className = "prompt-btn prompt-btn--submit";
            submitBtn.textContent = "Submit";
            submitBtn.addEventListener("click", () => {
                submitPromptResponse(prompt.request_id, textInput.value);
            });

            const cancelBtn = createCancelBtn(prompt.request_id);

            inputRow.appendChild(textInput);
            inputRow.appendChild(submitBtn);
            inputRow.appendChild(cancelBtn);
            container.appendChild(inputRow);

            setTimeout(() => textInput.focus(), 50);
        }

        // Insert into footer
        const footer = document.querySelector("footer");
        footer.appendChild(container);

        // Global keyboard handler for prompt
        container._focusIndex = -1;

        container._keyHandler = (e) => {
            if (e.key === "Escape") {
                cancelPrompt(prompt.request_id);
            } else if (prompt.prompt_type === "confirm") {
                if (e.key === "y" || e.key === "Y") {
                    submitPromptResponse(prompt.request_id, "yes");
                } else if (e.key === "n" || e.key === "N") {
                    submitPromptResponse(prompt.request_id, "no");
                }
            } else if (prompt.prompt_type === "select" || prompt.prompt_type === "multiselect") {
                const options = container.querySelectorAll(".prompt-option");
                if (!options.length) return;

                if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                    e.preventDefault();
                    // Remove previous focus
                    if (container._focusIndex >= 0) {
                        options[container._focusIndex].classList.remove("focused");
                    }
                    if (e.key === "ArrowDown") {
                        container._focusIndex = (container._focusIndex + 1) % options.length;
                    } else {
                        container._focusIndex = (container._focusIndex - 1 + options.length) % options.length;
                    }
                    options[container._focusIndex].classList.add("focused");
                    options[container._focusIndex].scrollIntoView({ block: "nearest" });
                } else if (e.key === "Enter" && container._focusIndex >= 0) {
                    e.preventDefault();
                    options[container._focusIndex].click();
                    // For single select, auto-submit on Enter
                    if (prompt.prompt_type === "select") {
                        const value = options[container._focusIndex].dataset.value;
                        submitPromptResponse(prompt.request_id, value);
                    }
                } else if (e.key === " " && container._focusIndex >= 0) {
                    e.preventDefault();
                    options[container._focusIndex].click();
                }
            }
        };
        document.addEventListener("keydown", container._keyHandler);
    }

    function createCancelBtn(requestId) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "prompt-btn prompt-btn--cancel";
        btn.textContent = "Cancel";
        btn.addEventListener("click", () => cancelPrompt(requestId));
        return btn;
    }

    let submitting = false;

    async function submitPromptResponse(requestId, response) {
        if (submitting) return;
        submitting = true;

        // Disable all prompt buttons to prevent double-submit
        document.querySelectorAll(".prompt-ui button").forEach((b) => { b.disabled = true; });

        try {
            const resp = await fetch(BASE_PATH + "/api/user-prompt-reply", {
                method: "POST",
                headers: authHeaders({ "Content-Type": "application/json" }),
                body: JSON.stringify({ request_id: requestId, status: "answered", response }),
            });
            if (!resp.ok) {
                const data = await resp.json().catch(() => ({}));
                console.error("Prompt reply error:", resp.status, data);
                showPromptError("Failed to submit response (server error). Try again.");
                return;
            }
            dismissPromptUI();
        } catch (err) {
            console.error("Failed to submit prompt response:", err);
            showPromptError("Failed to submit response (network error). Try again.");
        } finally {
            submitting = false;
            // Re-enable buttons in case of error (UI not dismissed)
            document.querySelectorAll(".prompt-ui button").forEach((b) => { b.disabled = false; });
        }
    }

    async function cancelPrompt(requestId) {
        if (submitting) return;
        submitting = true;

        try {
            await fetch(BASE_PATH + "/api/user-prompt-reply", {
                method: "POST",
                headers: authHeaders({ "Content-Type": "application/json" }),
                body: JSON.stringify({ request_id: requestId, status: "cancelled", response: "" }),
            });
        } catch (err) {
            console.error("Failed to cancel prompt:", err);
        } finally {
            submitting = false;
        }
        dismissPromptUI();
    }

    function showPromptError(message) {
        const ui = document.querySelector(".prompt-ui");
        if (!ui) return;
        // Remove previous error if any
        const prev = ui.querySelector(".prompt-error");
        if (prev) prev.remove();
        const errEl = document.createElement("div");
        errEl.className = "prompt-error";
        errEl.textContent = message;
        ui.appendChild(errEl);
    }

    function dismissPromptUI(keepState) {
        const ui = document.querySelector(".prompt-ui");
        if (ui) {
            if (ui._keyHandler) {
                document.removeEventListener("keydown", ui._keyHandler);
            }
            ui.remove();
        }
        if (!keepState) {
            // Restore normal form
            form.style.display = "flex";
            input.value = savedInputValue;
            input.focus();
            activePrompt = null;
        }
    }

    // --- Embedded mode: hide header when loaded inside platform iframe ---
    if (BASE_PATH) {
        var header = document.querySelector("header");
        if (header) header.style.display = "none";
    }

    // --- Accept layout/theme commands from platform via postMessage ---
    window.addEventListener("message", function (e) {
        if (!e.data || typeof e.data !== "object") return;
        if (e.data.type === "setLayout") {
            var idx = LAYOUTS.indexOf(e.data.layout);
            if (idx >= 0) applyLayout(idx);
        } else if (e.data.type === "setTheme") {
            document.documentElement.dataset.theme = e.data.theme || "dark";
        }
    });

    // --- Initialize default layout ---
    applyLayout(0);
})();
