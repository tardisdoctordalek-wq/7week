(() => {
  "use strict";

  const APP_TOKEN = document.querySelector('meta[name="app-token"]')?.content || "";

  const state = {
    config: null,
    modelsByLabel: {},
    providers: {}, // providerId -> { name, prefix, savedKey, currentKey, notice }
    files: [],     // [{ id, name, kind, pageCount, emptyPages }]
    records: "",
    mode: "",
    weeks: 4,
    busy: false,
    completedKeys: new Set(),
    result: null,
  };

  // Elements
  const el = {
    updateBanner: document.getElementById("update-banner"),
    updateBannerLink: document.getElementById("update-banner-link"),
    updateBannerClose: document.getElementById("update-banner-close"),
    modelSelect: document.getElementById("model-select"),
    apiKeyLabel: document.getElementById("api-key-label"),
    apiKeyInput: document.getElementById("api-key-input"),
    toggleKeyBtn: document.getElementById("toggle-key-visibility"),
    keyNoticeAlert: document.getElementById("key-notice-alert"),
    keyStatusAlert: document.getElementById("key-status-alert"),
    saveKeyBtn: document.getElementById("save-key-btn"),
    deleteKeyBtn: document.getElementById("delete-key-btn"),
    googleWarning: document.getElementById("google-free-warning"),
    templateText: document.getElementById("template-text"),

    dropzone: document.getElementById("pdf-dropzone"),
    fileInput: document.getElementById("pdf-file-input"),
    pdfError: document.getElementById("pdf-error"),
    fileListSection: document.getElementById("file-list-section"),
    fileList: document.getElementById("pdf-file-list"),
    clearFilesBtn: document.getElementById("clear-files-btn"),
    scannedWarning: document.getElementById("scanned-warning"),

    stepConfirm: document.getElementById("step-confirm"),
    recordsPreview: document.getElementById("records-preview"),
    confirmCheckbox: document.getElementById("confirm-privacy-checkbox"),

    stepGenerate: document.getElementById("step-generate"),
    modeRadioGroup: document.getElementById("mode-radio-group"),
    manualAccidentInput: document.getElementById("manual-accident-input"),
    clearAccidentBtn: document.getElementById("clear-accident-btn"),
    weeksRadioGroup: document.getElementById("weeks-radio-group"),
    manualPlanCaption: document.getElementById("manual-plan-caption"),
    memoInput: document.getElementById("doctor-memo-input"),
    generateBtn: document.getElementById("generate-btn"),
    regenerateBtn: document.getElementById("regenerate-btn"),
    streamPanel: document.getElementById("stream-panel"),
    streamOutput: document.getElementById("stream-output"),
    generateError: document.getElementById("generate-error"),

    resultCard: document.getElementById("result-card"),
    reusedBanner: document.getElementById("reused-banner"),
    truncatedBanner: document.getElementById("truncated-banner"),
    accidentBanner: document.getElementById("accident-banner"),
    tabReviewTextarea: document.getElementById("tab-review-textarea"),
    tabSubmitTextarea: document.getElementById("tab-submit-textarea"),
    tabCheckContent: document.getElementById("tab-check-content"),
    copyReviewBtn: document.getElementById("copy-review-btn"),
    copySubmitBtn: document.getElementById("copy-submit-btn"),
    downloadSubmitBtn: document.getElementById("download-submit-btn"),
    usageFooter: document.getElementById("usage-footer"),
  };

  async function apiFetch(path, options = {}) {
    const headers = {
      "X-App-Token": APP_TOKEN,
      ...(options.headers || {}),
    };
    if (options.body && typeof options.body === "object" && !(options.body instanceof FormData)) {
      headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(options.body);
    }
    return fetch(path, { ...options, headers });
  }

  function showAlert(node, type, message) {
    if (!message) {
      node.className = "alert hidden";
      node.textContent = "";
      return;
    }
    node.className = `alert alert-${type}`;
    node.textContent = message;
  }

  function guessKind(filename) {
    const rules = [
      ["입원", "입원"],
      ["통원", "통원"],
      ["외래", "통원"],
      ["진단", "진단서"],
      ["영상", "영상·검사"],
      ["검사", "영상·검사"],
    ];
    for (const [word, kind] of rules) {
      if (filename.includes(word)) return kind;
    }
    return "통원";
  }

  function currentModel() {
    return state.modelsByLabel[el.modelSelect.value];
  }

  function validateKey(provider, key) {
    if (!key) return { error: null, warning: null, valid: false };
    for (let i = 0; i < key.length; i++) {
      const code = key.charCodeAt(i);
      if (code > 127 || /\s/.test(key[i])) {
        return {
          error: "키에 띄어쓰기나 한글 등 키가 아닌 글자가 들어 있습니다. 키만 다시 복사해 붙여넣어 주세요.",
          warning: null,
          valid: false,
        };
      }
    }
    if (!key.startsWith(provider.prefix)) {
      return {
        error: null,
        warning: `${provider.name} 키는 보통 '${provider.prefix}'로 시작합니다. 맞는 키인지 확인해 주세요.`,
        valid: true,
      };
    }
    return { error: null, warning: null, valid: true };
  }

  async function computeRequestKey() {
    const model = currentModel();
    if (!model || !state.records) return "";
    const raw = [model.id, state.mode, state.records, el.memoInput.value].join("\0");
    const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(raw));
    return Array.from(new Uint8Array(buf)).map((b) => b.toString(16).padStart(2, "0")).join("");
  }

  async function syncActionButtons() {
    const model = currentModel();
    if (!model) return;
    const prov = state.providers[model.provider];
    const key = (prov.currentKey || "").trim();
    const { valid } = validateKey(prov, key);

    const ready = !state.busy && state.files.length > 0 && Boolean(state.records) && el.confirmCheckbox.checked && valid;
    el.generateBtn.disabled = !ready;

    const reqKey = await computeRequestKey();
    const alreadyDone = reqKey && state.completedKeys.has(reqKey);
    el.regenerateBtn.classList.toggle("hidden", !alreadyDone);
    el.regenerateBtn.disabled = !ready;
  }

  function syncProviderUI() {
    const model = currentModel();
    if (!model) return;
    const pid = model.provider;
    const prov = state.providers[pid];

    el.apiKeyLabel.textContent = `${prov.name} API 키`;
    el.apiKeyInput.value = prov.currentKey;
    if (pid === "google") {
      el.googleWarning.textContent = model.paidOnly
        ? "이 모델은 Google 유료(결제 등록) 키 전용입니다. 유료 사용은 구글 제품 개선(학습) 대상에서 제외됩니다. 무료 키로 쓰시려면 Gemini Helium·3.8 Flash·3.5 Flash-Lite를 선택해 주세요."
        : "Google 무료 키(결제 미등록)로 쓰면, 구글 약관상 입력 자료가 제품 개선에 사용되고 사람 검토자가 읽을 수 있습니다. 결제를 등록한 유료 사용은 해당되지 않습니다.";
    }
    el.googleWarning.classList.toggle("hidden", pid !== "google");

    showAlert(el.keyNoticeAlert, "info", prov.notice);

    const key = prov.currentKey.trim();
    const { error, warning, valid } = validateKey(prov, key);
    if (error) {
      showAlert(el.keyStatusAlert, "error", error);
    } else if (warning) {
      showAlert(el.keyStatusAlert, "warn", warning);
    } else {
      showAlert(el.keyStatusAlert, "info", "");
    }

    const canSave = valid && key !== prov.savedKey;
    const canDelete = Boolean(prov.savedKey) && key === prov.savedKey;
    el.saveKeyBtn.classList.toggle("hidden", !canSave);
    el.deleteKeyBtn.classList.toggle("hidden", !canDelete);
    syncActionButtons();
  }

  function setBusy(busy) {
    state.busy = busy;
    const controls = document.querySelectorAll(
      "#model-select, #api-key-input, #save-key-btn, #delete-key-btn, #clear-files-btn, " +
      "#confirm-privacy-checkbox, #manual-accident-input, #clear-accident-btn, #doctor-memo-input, " +
      ".kind-select, .remove-file-btn, input[name='mode'], input[name='weeks']"
    );
    controls.forEach((c) => { c.disabled = busy; });
    el.dropzone.classList.toggle("disabled", busy);
    syncActionButtons();
  }

  function renderRadioCards(container, groupName, items, selectedValue, onChange) {
    container.innerHTML = "";
    for (const item of items) {
      const label = document.createElement("label");
      label.className = "radio-card" + (item.value === selectedValue ? " selected" : "");
      const input = document.createElement("input");
      input.type = "radio";
      input.name = groupName;
      input.value = String(item.value);
      input.checked = item.value === selectedValue;
      input.disabled = state.busy;
      input.addEventListener("change", () => {
        if (!input.checked) return;
        container.querySelectorAll(".radio-card").forEach((c) => c.classList.remove("selected"));
        label.classList.add("selected");
        onChange(item.value);
      });

      const textWrap = document.createElement("div");
      textWrap.className = "radio-card-label";
      const title = document.createElement("span");
      title.className = "radio-card-title";
      title.textContent = item.title;
      textWrap.appendChild(title);
      if (item.desc) {
        const desc = document.createElement("span");
        desc.className = "radio-card-desc";
        desc.textContent = item.desc;
        textWrap.appendChild(desc);
      }

      label.appendChild(input);
      label.appendChild(textWrap);
      container.appendChild(label);
    }
  }

  function renderFileList() {
    const hasFiles = state.files.length > 0;
    el.fileListSection.classList.toggle("hidden", !hasFiles);
    el.stepConfirm.classList.toggle("hidden", !hasFiles);
    el.stepGenerate.classList.toggle("hidden", !hasFiles);
    el.fileList.innerHTML = "";

    for (const f of state.files) {
      const row = document.createElement("div");
      row.className = "file-row";

      const info = document.createElement("div");
      info.className = "file-info";
      const nameSpan = document.createElement("span");
      nameSpan.className = "file-name";
      nameSpan.textContent = `📄 ${f.name}`;
      nameSpan.title = f.name;
      const metaSpan = document.createElement("span");
      metaSpan.className = "file-meta";
      metaSpan.textContent = f.pageCount ? `${f.pageCount}쪽` : "";
      info.appendChild(nameSpan);
      info.appendChild(metaSpan);

      const select = document.createElement("select");
      select.className = "kind-select";
      select.disabled = state.busy;
      select.setAttribute("aria-label", `${f.name} 기록 종류`);
      for (const k of state.config.recordKinds) {
        const opt = document.createElement("option");
        opt.value = k;
        opt.textContent = k;
        opt.selected = k === f.kind;
        select.appendChild(opt);
      }
      select.addEventListener("change", async () => {
        f.kind = select.value;
        await refreshExtractedRecords([]);
      });

      const removeBtn = document.createElement("button");
      removeBtn.type = "button";
      removeBtn.className = "btn btn-sm remove-file-btn";
      removeBtn.textContent = "제외";
      removeBtn.disabled = state.busy;
      removeBtn.addEventListener("click", async () => {
        state.files = state.files.filter((x) => x.id !== f.id);
        await refreshExtractedRecords([]);
      });

      row.appendChild(info);
      row.appendChild(select);
      row.appendChild(removeBtn);
      el.fileList.appendChild(row);
    }
  }

  function arrayBufferToBase64(buffer) {
    const bytes = new Uint8Array(buffer);
    const chunkSize = 0x8000;
    const chunks = [];
    for (let i = 0; i < bytes.length; i += chunkSize) {
      chunks.push(String.fromCharCode.apply(null, bytes.subarray(i, i + chunkSize)));
    }
    return btoa(chunks.join(""));
  }

  async function handlePickedFiles(fileList) {
    const picked = Array.from(fileList || []).filter((f) => f.name.toLowerCase().endsWith(".pdf") || f.type === "application/pdf");
    if (!picked.length) return;

    showAlert(el.pdfError, "error", "");
    const payloadNew = [];
    for (const f of picked) {
      const buf = await f.arrayBuffer();
      const hashBuf = await crypto.subtle.digest("SHA-256", buf);
      const hashHex = Array.from(new Uint8Array(hashBuf)).map((b) => b.toString(16).padStart(2, "0")).join("");
      const id = `${hashHex}_${f.name}`;
      if (state.files.some((existing) => existing.id === id)) continue;
      const entry = { id, name: f.name, kind: guessKind(f.name), pageCount: 0, emptyPages: [] };
      state.files.push(entry);
      payloadNew.push({ id, name: f.name, kind: entry.kind, dataBase64: arrayBufferToBase64(buf) });
    }

    if (payloadNew.length > 0) {
      // 새 파일이 추가되면 전송 내용을 다시 확인하도록 체크 해제
      el.confirmCheckbox.checked = false;
    }
    await refreshExtractedRecords(payloadNew);
  }

  async function refreshExtractedRecords(newUploads) {
    if (state.files.length === 0) {
      state.records = "";
      el.recordsPreview.value = "";
      showAlert(el.scannedWarning, "warn", "");
      showAlert(el.pdfError, "error", "");
      renderFileList();
      syncActionButtons();
      return;
    }

    const newById = Object.fromEntries(newUploads.map((u) => [u.id, u.dataBase64]));
    const reqFiles = state.files.map((f) => ({
      id: f.id,
      name: f.name,
      kind: f.kind,
      ...(newById[f.id] ? { dataBase64: newById[f.id] } : {}),
    }));

    try {
      const resp = await apiFetch("/api/pdf/extract", { method: "POST", body: { files: reqFiles } });
      const data = await resp.json();
      if (!resp.ok) {
        // 실패한 새로 추가된 파일 제거
        const failedIds = new Set(newUploads.map((u) => u.id));
        state.files = state.files.filter((f) => !failedIds.has(f.id));
        showAlert(el.pdfError, "error", data.error || "PDF를 읽지 못했습니다.");
        renderFileList();
        syncActionButtons();
        return;
      }

      showAlert(el.pdfError, "error", "");
      state.records = data.records || "";
      el.recordsPreview.value = state.records;

      const metaById = Object.fromEntries((data.files || []).map((m) => [m.id, m]));
      for (const f of state.files) {
        if (metaById[f.id]) {
          f.pageCount = metaById[f.id].pageCount;
          f.emptyPages = metaById[f.id].emptyPages;
        }
      }

      if (data.scannedSummary) {
        showAlert(
          el.scannedWarning,
          "warn",
          `글자를 추출하지 못한 쪽이 있습니다: ${data.scannedSummary}\n\n` +
            "스캔(사진) PDF로 보입니다. 이 쪽들의 내용은 AI에 전달되지 않습니다. EMR에서 PDF로 직접 출력한 파일을 사용해 주세요."
        );
      } else {
        showAlert(el.scannedWarning, "warn", "");
      }

      renderFileList();
      syncActionButtons();
    } catch (err) {
      showAlert(el.pdfError, "error", `PDF 처리 중 오류가 발생했습니다 (${err.message})`);
    }
  }

  function formatDotDate(isoStr) {
    return isoStr ? isoStr.replaceAll("-", ".") : "";
  }

  async function updatePlanAndResultView() {
    const manualIso = el.manualAccidentInput.value || "";
    el.clearAccidentBtn.classList.toggle("hidden", !manualIso);

    const draft = state.result ? state.result.draft : "";
    const aiIso = state.result ? (state.result.aiAccident || "") : "";

    if (!manualIso && !state.result) {
      el.manualPlanCaption.classList.add("hidden");
      return;
    }

    const resp = await apiFetch("/api/plan/render", {
      method: "POST",
      body: {
        draft,
        manualAccident: manualIso || null,
        aiAccident: aiIso || null,
        weeks: state.weeks,
      },
    });
    if (!resp.ok) return;
    const planData = await resp.json();

    if (manualIso && planData.manualStartDate && planData.manualEndDate) {
      el.manualPlanCaption.textContent =
        `입력한 사고일 기준 추가 치료 기간: ${planData.manualStartDate} ~ ${planData.manualEndDate} (${state.weeks}주)`;
      el.manualPlanCaption.classList.remove("hidden");
    } else {
      el.manualPlanCaption.classList.add("hidden");
    }

    if (!state.result) return;

    // 사고일 확인 배너 표시
    const r = state.result;
    if (manualIso) {
      let msg = `7번 날짜는 입력하신 사고일 ${formatDotDate(manualIso)} 기준입니다.`;
      let bannerType = "info";
      if (aiIso && aiIso !== manualIso) {
        msg += `\n참고: AI가 진료기록에서 찾은 사고일은 ${formatDotDate(aiIso)}로, 입력하신 날짜와 다릅니다.`;
        bannerType = "warn";
      }
      showAlert(el.accidentBanner, bannerType, msg);
    } else if (aiIso) {
      const ev = r.aiEvidence ? ` ${r.aiEvidence}` : "";
      showAlert(
        el.accidentBanner,
        "warn",
        `⚠️ 7번 날짜는 AI가 진료기록에서 찾은 사고일 ${formatDotDate(aiIso)}${ev} 기준입니다. ` +
          "반드시 진료기록과 대조해 확인해 주세요. 틀리면 위의 사고일 칸에 직접 입력하면 7번이 바로 바뀝니다 (추가 비용 없음)."
      );
    } else {
      showAlert(
        el.accidentBanner,
        "error",
        "AI가 진료기록에서 사고일을 찾지 못했습니다. 위의 사고일 칸에 입력하면 7번 날짜가 채워집니다 (추가 비용 없음)."
      );
    }

    el.tabReviewTextarea.value = planData.finalDraft;
    el.tabSubmitTextarea.value = planData.submitText;
    el.tabCheckContent.textContent = r.review || "검토사항이 출력되지 않았습니다.";

    const krw = Math.round(r.cost * state.config.krwPerUsd).toLocaleString("ko-KR");
    const googleFreeNote = r.provider === "google" && !r.paidOnly ? " · Google 무료 키라면 실제 청구액은 0원" : "";
    el.usageFooter.textContent =
      `${r.model} · ${r.mode} · 추가 치료 ${state.weeks}주 · ` +
      `입력 ${r.inputTokens.toLocaleString("ko-KR")} 토큰 · 출력 ${r.outputTokens.toLocaleString("ko-KR")} 토큰 (AI 사고과정 포함) · ` +
      `이번 비용 약 $${r.cost.toFixed(4)} ≈ ${krw}원 (환율 ${state.config.krwPerUsd.toLocaleString("ko-KR")}원 가정)` +
      googleFreeNote;
  }

  async function runGenerate(force = false) {
    if (state.busy) return;
    const model = currentModel();
    const prov = state.providers[model.provider];
    const apiKey = prov.currentKey.trim();

    showAlert(el.generateError, "error", "");
    setBusy(true);
    el.streamOutput.textContent = "";
    el.streamPanel.classList.remove("hidden");

    let streamedText = "";
    let rafPending = false;
    const scheduleStreamRender = () => {
      if (rafPending) return;
      rafPending = true;
      requestAnimationFrame(() => {
        rafPending = false;
        el.streamOutput.textContent = streamedText;
        el.streamOutput.scrollTop = el.streamOutput.scrollHeight;
      });
    };

    try {
      const resp = await apiFetch("/api/generate", {
        method: "POST",
        body: {
          modelLabel: model.label,
          apiKey,
          mode: state.mode,
          records: state.records,
          memo: el.memoInput.value,
          force,
        },
      });

      if (!resp.ok || !resp.body) {
        const errData = await resp.json().catch(() => ({}));
        throw new Error(errData.error || `요청 실패 (${resp.status})`);
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let idx;
        while ((idx = buffer.indexOf("\n\n")) !== -1) {
          const block = buffer.slice(0, idx);
          buffer = buffer.slice(idx + 2);
          for (const line of block.split("\n")) {
            if (!line.startsWith("data:")) continue;
            const ev = JSON.parse(line.slice(5).trim());
            if (ev.type === "chunk") {
              streamedText += ev.text;
              scheduleStreamRender();
            } else if (ev.type === "error") {
              throw new Error(ev.error);
            } else if (ev.type === "done") {
              state.result = ev.result;
              state.completedKeys.add(ev.result.requestId);
              el.reusedBanner.classList.toggle("hidden", !ev.result.reused);
              el.truncatedBanner.classList.toggle("hidden", !ev.result.truncated);
              el.resultCard.classList.remove("hidden");
              await updatePlanAndResultView();
            }
          }
        }
      }
    } catch (err) {
      showAlert(el.generateError, "error", err.message || "초안 작성 중 오류가 발생했습니다.");
    } finally {
      el.streamPanel.classList.add("hidden");
      setBusy(false);
    }
  }

  function flashButton(btn, label) {
    const orig = btn.textContent;
    btn.textContent = label;
    setTimeout(() => { btn.textContent = orig; }, 1400);
  }

  async function init() {
    const resp = await apiFetch("/api/config");
    const cfg = await resp.json();
    state.config = cfg;

    el.templateText.textContent = cfg.template;

    for (const [pid, pinfo] of Object.entries(cfg.providers)) {
      state.providers[pid] = {
        name: pinfo.name,
        prefix: pinfo.prefix,
        savedKey: pinfo.savedKey || "",
        currentKey: pinfo.savedKey || "",
        notice: pinfo.notice || "",
      };
    }

    for (const m of cfg.models) {
      state.modelsByLabel[m.label] = m;
      const opt = document.createElement("option");
      opt.value = m.label;
      opt.textContent = m.label;
      el.modelSelect.appendChild(opt);
    }

    state.mode = cfg.modes[0];
    renderRadioCards(
      el.modeRadioGroup,
      "mode",
      cfg.modes.map((m) => ({
        value: m,
        title: m,
        desc: m.includes("예후")
          ? "기록된 수치 변화(예: VAS 8→5)에서 나오는 예후 문장까지 포함합니다."
          : "예후 문장 없이 진료기록에 적힌 사실과 소견만 서술합니다.",
      })),
      state.mode,
      (val) => {
        state.mode = val;
        syncActionButtons();
      }
    );

    state.weeks = cfg.weekOptions[0].weeks;
    renderRadioCards(
      el.weeksRadioGroup,
      "weeks",
      cfg.weekOptions.map((w) => ({
        value: w.weeks,
        title: `${w.weeks}주 (완화 ${w.relief}주·재활 ${w.rehab}주)`,
      })),
      state.weeks,
      async (val) => {
        state.weeks = Number(val);
        await updatePlanAndResultView();
      }
    );

    // Events
    el.modelSelect.addEventListener("change", syncProviderUI);

    el.apiKeyInput.addEventListener("input", () => {
      const model = currentModel();
      if (!model) return;
      state.providers[model.provider].currentKey = el.apiKeyInput.value;
      syncProviderUI();
    });

    el.toggleKeyBtn.addEventListener("click", () => {
      const isHidden = el.apiKeyInput.type === "password";
      el.apiKeyInput.type = isHidden ? "text" : "password";
      el.toggleKeyBtn.textContent = isHidden ? "숨김" : "보기";
    });

    el.saveKeyBtn.addEventListener("click", async () => {
      const model = currentModel();
      const pid = model.provider;
      const key = state.providers[pid].currentKey.trim();
      const res = await apiFetch("/api/key/save", { method: "POST", body: { providerId: pid, key } });
      const data = await res.json();
      if (!res.ok) {
        showAlert(el.keyStatusAlert, "error", data.error || "키 저장에 실패했습니다.");
        return;
      }
      state.providers[pid].savedKey = key;
      state.providers[pid].currentKey = key;
      state.providers[pid].notice = "";
      syncProviderUI();
      showAlert(el.keyStatusAlert, "success", data.message);
    });

    el.deleteKeyBtn.addEventListener("click", async () => {
      const model = currentModel();
      const pid = model.provider;
      await apiFetch("/api/key/delete", { method: "POST", body: { providerId: pid } });
      state.providers[pid].savedKey = "";
      state.providers[pid].currentKey = "";
      syncProviderUI();
    });

    el.dropzone.addEventListener("click", () => {
      if (!state.busy) el.fileInput.click();
    });
    el.dropzone.addEventListener("keydown", (e) => {
      if (!state.busy && (e.key === "Enter" || e.key === " ")) {
        e.preventDefault();
        el.fileInput.click();
      }
    });
    el.fileInput.addEventListener("change", async () => {
      await handlePickedFiles(el.fileInput.files);
      el.fileInput.value = "";
    });

    el.dropzone.addEventListener("dragover", (e) => {
      e.preventDefault();
      if (!state.busy) el.dropzone.classList.add("dragover");
    });
    el.dropzone.addEventListener("dragleave", () => el.dropzone.classList.remove("dragover"));
    el.dropzone.addEventListener("drop", async (e) => {
      e.preventDefault();
      el.dropzone.classList.remove("dragover");
      if (!state.busy) await handlePickedFiles(e.dataTransfer.files);
    });

    el.clearFilesBtn.addEventListener("click", async () => {
      state.files = [];
      el.confirmCheckbox.checked = false;
      await refreshExtractedRecords([]);
    });

    el.confirmCheckbox.addEventListener("change", syncActionButtons);
    el.memoInput.addEventListener("input", syncActionButtons);

    el.manualAccidentInput.addEventListener("change", updatePlanAndResultView);
    el.clearAccidentBtn.addEventListener("click", async () => {
      el.manualAccidentInput.value = "";
      await updatePlanAndResultView();
    });

    el.generateBtn.addEventListener("click", () => runGenerate(false));
    el.regenerateBtn.addEventListener("click", () => runGenerate(true));

    // Tabs
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.dataset.tab;
        document.querySelectorAll(".tab-btn").forEach((b) => {
          const active = b === btn;
          b.classList.toggle("active", active);
          b.setAttribute("aria-selected", String(active));
        });
        document.querySelectorAll(".tab-pane").forEach((pane) => {
          pane.classList.toggle("active", pane.id === `tab-pane-${target}`);
        });
      });
    });

    el.copyReviewBtn.addEventListener("click", async () => {
      await navigator.clipboard.writeText(el.tabReviewTextarea.value);
      flashButton(el.copyReviewBtn, "복사됨 ✓");
    });

    el.copySubmitBtn.addEventListener("click", async () => {
      await navigator.clipboard.writeText(el.tabSubmitTextarea.value);
      flashButton(el.copySubmitBtn, "복사됨 ✓");
    });

    el.downloadSubmitBtn.addEventListener("click", () => {
      const blob = new Blob([el.tabSubmitTextarea.value], { type: "text/plain;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "소견서_초안.txt";
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    });

    el.updateBannerClose.addEventListener("click", () => {
      el.updateBanner.classList.add("hidden");
    });

    async function checkUpdateLater() {
      try {
        const updateResp = await apiFetch("/api/update-check");
        if (!updateResp.ok) return;
        const data = await updateResp.json();
        if (!data.updateAvailable || !data.latestVersion) return;
        const url = typeof data.releaseUrl === "string" && data.releaseUrl.startsWith("https://github.com/")
          ? data.releaseUrl
          : "https://github.com/tardisdoctordalek-wq/7week/releases";
        el.updateBannerLink.href = url;
        el.updateBannerLink.textContent = `새 버전(${data.latestVersion})이 나왔습니다 — 여기를 누르면 릴리즈 페이지로 이동합니다 ↗`;
        el.updateBanner.classList.remove("hidden");
      } catch {
        // 오프라인이거나 확인에 실패하면 조용히 넘어간다.
      }
    }

    syncProviderUI();
    setTimeout(checkUpdateLater, 1500);
  }

  init();
})();
