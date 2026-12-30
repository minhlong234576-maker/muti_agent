/**
 * UI Panels, Artifact Viewer, Needs You Inbox, Agent Config & Telegram Modals.
 */

import { apiFetch } from './ws_client.js';

const STATUS_LABELS = {
  idle: 'Chờ',
  running: 'Đang chạy',
  waiting_approval: 'Chờ duyệt',
  needs_human_review: 'Cần người duyệt',
  rework: 'Làm lại',
  completed: 'Xong',
  failed: 'Lỗi',
  cancelled: 'Đã hủy',
};
const AGENT_LABELS = {
  boss: '0. Apex — Sếp Tổng',
  pm: '1. Atlas — PM',
  ux: '2. Pixel — UI/UX',
  arch: '3. Nova — Architect',
  be: '4. Cipher — Backend',
  fe: '5. Lyra — Frontend (Web)',
  qa: '6. Vega — QA/Security',
  devops: '7. Orion — DevOps',
};

export class OfficeUiPanels {
  constructor(wsClient, canvas25d) {
    this.ws = wsClient;
    this.canvas = canvas25d;
    this.skillsByAgent = {};
    this.mcpsByAgent = {};
    this.artifacts = {};
    this.selectedArtifactKey = null;
    this.activeProjectId = null;
    this.streamBuffers = {};
    this.projectType = 'web';
    this._hasSnapshot = false;
    this._streamingFollow = true;

    this._bindEvents();
  }

  _getAgentLabel(aid) {
    if (aid === 'fe') {
      return this.projectType === 'app' ? '5. Lyra — Mobile App' : '5. Lyra — Frontend (Web)';
    }
    return AGENT_LABELS[aid];
  }

  async initData() {
    try {
      const [agents, skills, projects] = await Promise.all([
        apiFetch('/api/agents'),
        apiFetch('/api/skills'),
        apiFetch('/api/projects'),
      ]);
      this.skillsByAgent = skills.by_agent || {};
      this.mcpsByAgent = skills.mcps_by_agent || {};
      if (agents.length > 0) {
        this._updateSecretModeBadge(agents[0].secret_storage_mode);
      }
      this._renderProjectHistory(projects || []);
      if (!this._hasSnapshot) {
        this.renderSteps([]);
      }
    } catch (err) {
      console.error('Failed to load initial metadata:', err);
      if (!this._hasSnapshot) {
        this.renderSteps([]);
      }
      this.appendChat('Error', '#fb7185', `Không tải được cấu hình ban đầu: ${err.message}`);
    }
  }

  _updateSecretModeBadge(mode) {
    const badge = document.getElementById('secretModeBadge');
    if (!badge) return;
    if (mode === 'memory_only') {
      badge.textContent = 'RAM-only Keys';
      badge.className = 'badge badge-warn';
      badge.title = 'OS Keyring không khả dụng: API Key chỉ lưu tạm trong RAM.';
    } else {
      badge.textContent = 'Keyring';
      badge.className = 'badge badge-ok';
    }
  }

  showToast(message, variant = 'info') {
    const box = document.getElementById('toastContainer');
    if (!box) return;
    const el = document.createElement('div');
    el.className = `toast ${variant}`;
    el.textContent = message;
    box.appendChild(el);
    setTimeout(() => {
      el.remove();
    }, 3200);
  }

  _updatePipelineProgress() {
    const items = document.querySelectorAll('#stepList .step-status');
    let done = 0;
    items.forEach((span) => {
      if (span.textContent === STATUS_LABELS.completed) done += 1;
    });
    const bar = document.getElementById('pipelineProgress');
    const txt = document.getElementById('pipelineProgressText');
    if (bar) bar.value = done;
    if (txt) txt.textContent = `${done} / 8`;
  }

  _sendOrWarn(cmd) {
    if (!this.ws.send(cmd)) {
      this.appendChat('Error', '#fb7185', 'Chưa kết nối tới server WebSocket. Vui lòng đợi hoặc bấm "Thử lại".');
      return false;
    }
    return true;
  }

  _bindEvents() {
    document.getElementById('btnRetryWs').addEventListener('click', () => {
      this.ws.forceReconnect();
    });

    document.getElementById('btnNewSession').addEventListener('click', () => {
      this._resetNewSession();
      this.showToast('Đã tạo phiên làm việc mới.', 'ok');
    });

    document.getElementById('btnFollowStream').addEventListener('click', () => {
      this._streamingFollow = !this._streamingFollow;
      const btn = document.getElementById('btnFollowStream');
      btn.setAttribute('aria-pressed', this._streamingFollow ? 'true' : 'false');
      btn.classList.toggle('active-pill', this._streamingFollow);
      this.showToast(
        this._streamingFollow ? 'Đang tự động theo dõi agent mới nhất.' : 'Đã ghim tài liệu đang xem.',
        'info'
      );
    });

    document.getElementById('btnCopyArtifact').addEventListener('click', async () => {
      const content = document.getElementById('artifactContent').textContent || '';
      if (!content.trim()) return;
      try {
        await navigator.clipboard.writeText(content);
        this.showToast('Đã sao chép nội dung vào clipboard!', 'ok');
      } catch {
        this.showToast('Trình duyệt chặn sao chép tự động.', 'warn');
      }
    });

    document.getElementById('projectHistorySelect').addEventListener('change', async (e) => {
      const pid = e.target.value;
      if (!pid) {
        this._resetNewSession();
        return;
      }
      try {
        const detail = await apiFetch(`/api/projects/${pid}`);
        this._applySnapshot({
          project: detail.project,
          steps: detail.steps || [],
          artifacts: detail.artifacts,
          chat_logs: detail.chat_logs,
          pending_inbox: detail.project.pending_inbox,
          budget: {
            used_tokens: detail.project.total_tokens || 0,
            max_project_tokens: detail.project.max_project_tokens ?? 0,
          },
        });
      } catch (err) {
        this.appendChat('Error', '#fb7185', `Không tải được phiên cũ: ${err.message}`);
      }
    });

    document.getElementById('startProjectForm').addEventListener('submit', async (e) => {
      e.preventDefault();
      this._clearFormError();
      const nameEl = document.getElementById('projectNameInput');
      const name = nameEl.value.trim();
      if (!name) {
        this._showFormError('Vui lòng nhập tên dự án.');
        nameEl.focus();
        return;
      }
      const wsDir = document.getElementById('workspaceDirInput').value.trim();
      if (wsDir) {
        const valid = await this._inspectWorkspace(wsDir);
        if (!valid) {
          this._showFormError('Thư mục làm việc không hợp lệ. Vui lòng kiểm tra lại.');
          return;
        }
      }
      this._streamingFollow = true;
      const rawMax = Number(document.getElementById('maxTokensInput').value);
      const sent = this._sendOrWarn({
        type: 'start_project',
        name,
        project_brief: document.getElementById('projectBriefInput').value.trim(),
        project_type: document.getElementById('projectTypeSelect').value,
        auto_mode: document.getElementById('autoModeCheckbox').checked,
        max_project_tokens: Number.isFinite(rawMax) && rawMax >= 0 ? rawMax : 0,
        workspace_dir: wsDir,
      });
      if (sent) {
        document.getElementById('btnStartProject').disabled = true;
      }
    });

    document.getElementById('projectTypeSelect').addEventListener('change', (e) => {
      this.projectType = e.target.value || 'web';
      const feLabel = document.querySelector('#stepList .step-item[data-step-index="5"] .step-name');
      if (feLabel) feLabel.textContent = this._getAgentLabel('fe');
    });

    const wsInput = document.getElementById('workspaceDirInput');
    let wsDebounceTimer = null;
    wsInput.addEventListener('input', () => {
      clearTimeout(wsDebounceTimer);
      wsDebounceTimer = setTimeout(() => this._inspectWorkspace(wsInput.value), 400);
    });
    wsInput.addEventListener('change', () => {
      clearTimeout(wsDebounceTimer);
      this._inspectWorkspace(wsInput.value);
    });

    document.getElementById('btnBrowseWorkspace').addEventListener('click', async () => {
      const btn = document.getElementById('btnBrowseWorkspace');
      btn.disabled = true;
      try {
        const res = await apiFetch('/api/workspace/browse', { method: 'POST' });
        if (res.path) {
          wsInput.value = res.path;
          await this._inspectWorkspace(res.path);
        }
      } catch (err) {
        const st = document.getElementById('workspaceStatusText');
        st.textContent = err.message;
        st.style.color = 'var(--danger)';
      } finally {
        btn.disabled = false;
      }
    });

    document.getElementById('btnCancelRun').addEventListener('click', () => {
      if (window.confirm('Bạn có chắc muốn dừng tiến trình đang chạy?')) {
        this._sendOrWarn({ type: 'cancel_run' });
      }
    });

    document.getElementById('btnResumeProject').addEventListener('click', () => {
      if (this.activeProjectId) {
        this._sendOrWarn({ type: 'resume_project', project_id: this.activeProjectId });
      }
    });

    document.getElementById('btnApproveStep').addEventListener('click', () => {
      this._sendOrWarn({ type: 'approve_step', project_id: this.activeProjectId });
    });

    document.getElementById('btnReworkStep').addEventListener('click', () => {
      const note = document.getElementById('reworkNoteInput').value.trim() || 'Vui lòng chỉnh sửa lại bước này.';
      if (this._sendOrWarn({ type: 'request_rework', project_id: this.activeProjectId, note })) {
        document.getElementById('reworkNoteInput').value = '';
      }
    });

    document.getElementById('chatForm').addEventListener('submit', (e) => {
      e.preventDefault();
      const input = document.getElementById('chatInput');
      const text = input.value.trim();
      if (!text) return;
      if (this._sendOrWarn({ type: 'send_user_message', target: 'all', text })) {
        input.value = '';
      }
    });

    document.getElementById('btnExportProject').addEventListener('click', () => {
      if (!this.activeProjectId) return;
      this._sendOrWarn({ type: 'export_project', project_id: this.activeProjectId });
    });

    document.getElementById('btnNeedsYou').addEventListener('click', () => {
      const bar = document.getElementById('needsYouBar');
      if (!bar.classList.contains('hidden')) {
        bar.scrollIntoView({ behavior: 'smooth', block: 'center' });
        document.getElementById('reworkNoteInput').focus();
      } else {
        this.showToast('Hiện không có bước nào đang chờ duyệt tay.', 'info');
      }
    });

    // Light-dismiss fallback for browsers without native <dialog closedby="any">
    const agentDlg = document.getElementById('agentConfigDialog');
    const notifDlg = document.getElementById('notificationDialog');
    if (!('closedBy' in HTMLDialogElement.prototype)) {
      for (const dlg of [agentDlg, notifDlg]) {
        dlg.addEventListener('click', (event) => {
          if (event.target !== dlg) return;
          const rect = dlg.getBoundingClientRect();
          const inside =
            rect.top <= event.clientY &&
            event.clientY <= rect.top + rect.height &&
            rect.left <= event.clientX &&
            event.clientX <= rect.left + rect.width;
          if (!inside) dlg.close();
        });
      }
    }

    // Agent Modal
    document.getElementById('btnCloseAgentModal').addEventListener('click', () => agentDlg.close());
    document.getElementById('btnAddServiceApi').addEventListener('click', () => {
      this._currentServiceApis = this._currentServiceApis || [];
      this._currentServiceApis.push({
        id: `svc_${Date.now().toString(36)}`,
        name: 'Custom API',
        kind: 'custom_rest',
        base_url: 'https://',
        auth_header: 'Authorization',
        auth_prefix: 'Bearer',
        env_var_name: 'SERVICE_API_KEY',
        spec_notes: '',
      });
      this._renderServiceApis();
    });
    document.getElementById('agentConfigForm').addEventListener('submit', async (e) => {
      e.preventDefault();
      try {
        await this._saveAgentConfig();
        agentDlg.close();
      } catch (err) {
        this._showTestResult('cfgTestResult', false, `Lưu thất bại: ${err.message}`);
      }
    });
    document.getElementById('btnTestAgentConn').addEventListener('click', () => this._testAgentConn());

    // Notification Modal
    document.getElementById('btnNotifSettings').addEventListener('click', () => this._openNotifModal());
    document.getElementById('btnCloseNotifModal').addEventListener('click', () => notifDlg.close());
    document.getElementById('notificationForm').addEventListener('submit', async (e) => {
      e.preventDefault();
      try {
        await this._saveNotifConfig();
        notifDlg.close();
      } catch (err) {
        this._showTestResult('notifTestResult', false, `Lưu thất bại: ${err.message}`);
      }
    });
    document.getElementById('btnTestNotif').addEventListener('click', () => this._testNotif());
  }

  handleEvent(ev) {
    switch (ev.type) {
      case 'state_snapshot':
        this._applySnapshot(ev);
        break;
      case 'step_changed':
        this.canvas.setAgentStatus(ev.agent_id, ev.status);
        this.updateStepStatus(ev.step_index, ev.status, ev.rework_cycle || 0);
        break;
      case 'rework_triggered':
        this.appendChat(
          'Vega (QA)',
          '#fbbf24',
          `Rework vòng ${ev.cycle}/${ev.max_cycles} (${ev.issues_count} lỗi → ${ev.owners.join(', ')})`
        );
        break;
      case 'human_review_required': {
        const list = (ev.remaining_issues || [])
          .map((i) => `[${i.severity.toUpperCase()}] ${i.description}`)
          .join(' | ');
        this.appendChat('QA Gate', '#fb7185', `Dừng chờ người duyệt: ${ev.reason}${list ? ' — ' + list : ''}`);
        break;
      }
      case 'step_stream_chunk':
        this.streamBuffers[ev.agent_id] = (this.streamBuffers[ev.agent_id] || '') + ev.delta;
        if (this._streamingFollow || !this.selectedArtifactKey || this.selectedArtifactKey === ev.agent_id) {
          this.selectedArtifactKey = ev.agent_id;
          document.getElementById('activeArtifactName').textContent = `${ev.agent_id} (đang viết...)`;
          document.getElementById('artifactContent').textContent = this.streamBuffers[ev.agent_id];
        }
        break;
      case 'artifact_ready':
        this.artifacts[ev.agent_id] = { file_name: ev.file_name, content: ev.content };
        this.streamBuffers[ev.agent_id] = ev.content;
        this.renderArtifactTabs();
        this.selectArtifact(ev.agent_id, false);
        break;
      case 'packet_transferred':
        this.canvas.spawnPacket(ev.from_agent, ev.to_agent, ev.label, false);
        break;
      case 'qa_bug_detected':
        this.canvas.spawnPacket('qa', ev.back_to, 'BUG', true);
        this.canvas.showBubble('qa', ev.reason);
        break;
      case 'needs_you_updated':
        this.renderNeedsYou(ev.inbox);
        break;
      case 'budget_updated':
        this._renderBudget(ev.budget);
        break;
      case 'chat_message':
        this.appendChat(ev.sender, ev.color, ev.text);
        break;
      case 'connection_test_result':
        this._showTestResult('cfgTestResult', ev.ok, ev.message);
        break;
      case 'run_finished':
        document.getElementById('btnCancelRun').disabled = true;
        document.getElementById('btnStartProject').disabled = false;
        document.getElementById('btnExportProject').disabled = !this.activeProjectId;
        this.appendChat(
          'System',
          '#2dd4bf',
          `${ev.status}: ${ev.message}${ev.export_path ? ` → ${ev.export_path}` : ''}`
        );
        this.showToast(
          ev.status === 'completed' ? 'Dự án đã hoàn tất toàn bộ quy trình!' : `Kết thúc: ${ev.status}`,
          ev.status === 'completed' ? 'ok' : 'warn'
        );
        apiFetch('/api/projects').then((p) => this._renderProjectHistory(p)).catch(() => {});
        break;
      case 'error':
        document.getElementById('btnStartProject').disabled = false;
        this._showFormError(ev.message);
        this.appendChat('Error', '#fb7185', ev.message);
        break;
    }
  }

  _showFormError(msg) {
    const el = document.getElementById('formErrorBanner');
    if (!el) return;
    el.textContent = msg;
    el.classList.remove('hidden');
  }

  _clearFormError() {
    const el = document.getElementById('formErrorBanner');
    if (!el) return;
    el.textContent = '';
    el.classList.add('hidden');
  }

  async _inspectWorkspace(pathVal) {
    const statusEl = document.getElementById('workspaceStatusText');
    const trimmed = (pathVal || '').trim();
    if (!trimmed) {
      statusEl.textContent = 'Mặc định xuất ra ./exports/<project>/';
      statusEl.style.color = 'var(--muted)';
      return true;
    }
    try {
      const res = await apiFetch('/api/workspace/inspect', {
        method: 'POST',
        body: JSON.stringify({ workspace_dir: trimmed }),
      });
      if (res.valid) {
        statusEl.textContent = `Hợp lệ: ${res.path}`;
        statusEl.style.color = 'var(--ok)';
        return true;
      } else {
        statusEl.textContent = res.error || 'Thư mục không hợp lệ';
        statusEl.style.color = 'var(--danger)';
        return false;
      }
    } catch (err) {
      statusEl.textContent = err.message;
      statusEl.style.color = 'var(--danger)';
      return false;
    }
  }

  _renderProjectHistory(projects) {
    const sel = document.getElementById('projectHistorySelect');
    if (!sel) return;
    sel.replaceChildren();
    const freshOpt = document.createElement('option');
    freshOpt.value = '';
    freshOpt.textContent = '-- Phiên mới --';
    sel.appendChild(freshOpt);
    for (const p of projects) {
      const opt = document.createElement('option');
      opt.value = p.id;
      opt.textContent = `${p.name} (${p.status})`;
      if (this.activeProjectId === p.id) opt.selected = true;
      sel.appendChild(opt);
    }
  }

  _resetNewSession() {
    this.activeProjectId = null;
    this.artifacts = {};
    this.streamBuffers = {};
    this.selectedArtifactKey = null;
    this._streamingFollow = true;
    this._clearFormError();
    document.getElementById('projectHistorySelect').value = '';
    document.getElementById('projectNameInput').value = '';
    document.getElementById('projectBriefInput').value = '';
    document.getElementById('projectTypeSelect').value = 'web';
    this.projectType = 'web';
    document.getElementById('maxTokensInput').value = '0';
    document.getElementById('autoModeCheckbox').checked = false;
    document.getElementById('workspaceDirInput').value = '';
    const wsStatus = document.getElementById('workspaceStatusText');
    wsStatus.textContent = 'Mặc định xuất ra ./exports/<project>/';
    wsStatus.style.color = 'var(--muted)';
    document.getElementById('btnStartProject').disabled = false;
    document.getElementById('btnCancelRun').disabled = true;
    document.getElementById('btnExportProject').disabled = true;
    document.getElementById('btnResumeProject').classList.add('hidden');
    document.getElementById('activeArtifactName').textContent = 'Chưa có file';
    document.getElementById('artifactContent').textContent =
      'Nhập tên dự án & brief để bắt đầu phiên làm việc mới...';
    document.getElementById('artifactTabs').replaceChildren();
    document.getElementById('chatFeed').replaceChildren();
    document.getElementById('budgetText').textContent = '0 / ∞';
    this.renderNeedsYou(null);
    this.renderSteps([]);
    for (const aid of ['boss', 'pm', 'ux', 'arch', 'be', 'fe', 'qa', 'devops']) {
      this.canvas.setAgentStatus(aid, 'idle');
    }
    document.getElementById('projectNameInput').focus();
  }

  _applySnapshot(snap) {
    this._hasSnapshot = true;
    if (snap.secret_storage_mode) {
      this._updateSecretModeBadge(snap.secret_storage_mode);
    }
    if (snap.project) {
      this.activeProjectId = snap.project.id;
      this.projectType = snap.project.project_type || 'web';
      document.getElementById('projectNameInput').value = snap.project.name || '';
      document.getElementById('projectBriefInput').value = snap.project.project_brief || '';
      document.getElementById('projectTypeSelect').value = this.projectType;
      document.getElementById('maxTokensInput').value = String(snap.project.max_project_tokens ?? 0);
      document.getElementById('autoModeCheckbox').checked = Boolean(snap.project.auto_mode);
      document.getElementById('workspaceDirInput').value = snap.project.workspace_dir || '';
      const wsStatus = document.getElementById('workspaceStatusText');
      if (snap.project.workspace_dir) {
        wsStatus.textContent = `Workspace: ${snap.project.workspace_dir}`;
        wsStatus.style.color = 'var(--ok)';
      } else {
        wsStatus.textContent = 'Mặc định xuất ra ./exports/<project>/';
        wsStatus.style.color = 'var(--muted)';
      }
      const running = snap.project.status === 'running' || snap.project.status === 'waiting_approval';
      document.getElementById('btnExportProject').disabled = running;
      document.getElementById('btnCancelRun').disabled = !running;
      document.getElementById('btnStartProject').disabled = running;
      const resumeBtn = document.getElementById('btnResumeProject');
      resumeBtn.classList.toggle('hidden', snap.project.status !== 'interrupted');
      const histSel = document.getElementById('projectHistorySelect');
      if (histSel && Array.from(histSel.options).some((o) => o.value === snap.project.id)) {
        histSel.value = snap.project.id;
      }
    } else {
      document.getElementById('btnExportProject').disabled = true;
    }
    this.renderSteps(snap.steps || []);
    for (const st of snap.steps || []) {
      this.canvas.setAgentStatus(st.agent_id, st.status);
    }
    this.artifacts = {};
    this.streamBuffers = {};
    this.selectedArtifactKey = null;
    for (const art of snap.artifacts || []) {
      this.artifacts[art.step_key] = { file_name: art.file_name, content: art.content };
    }
    this.renderArtifactTabs();
    const keys = Object.keys(this.artifacts);
    if (keys.length > 0) {
      this.selectArtifact(keys[keys.length - 1]);
    } else {
      document.getElementById('activeArtifactName').textContent = 'Chưa có file';
      document.getElementById('artifactContent').textContent =
        'Chọn một bước hoặc khởi chạy dự án để xem nội dung sinh ra realtime...';
    }

    const feed = document.getElementById('chatFeed');
    feed.replaceChildren();
    for (const msg of snap.chat_logs || []) {
      this.appendChat(msg.sender, msg.color, msg.text);
    }
    this.renderNeedsYou(snap.pending_inbox);
    if (snap.budget) {
      this._renderBudget(snap.budget);
    }
  }

  _renderBudget(budget) {
    const limitLabel = budget.max_project_tokens > 0
      ? budget.max_project_tokens.toLocaleString()
      : '∞';
    document.getElementById('budgetText').textContent =
      `${budget.used_tokens.toLocaleString()} / ${limitLabel}`;
  }

  renderSteps(steps) {
    const ul = document.getElementById('stepList');
    ul.replaceChildren();
    const order = ['boss', 'pm', 'ux', 'arch', 'be', 'fe', 'qa', 'devops'];
    order.forEach((aid, idx) => {
      const stObj = steps.find((s) => s.agent_id === aid);
      const status = stObj ? stObj.status : 'idle';
      const cycle = stObj ? stObj.rework_cycle || 0 : 0;
      const li = document.createElement('li');
      li.className = `step-item ${status === 'running' ? 'active' : ''}`;
      li.dataset.stepIndex = String(idx);
      li.setAttribute('role', 'button');
      li.setAttribute('tabindex', '0');

      const leftSpan = document.createElement('span');
      const nameSpan = document.createElement('span');
      nameSpan.className = 'step-name';
      nameSpan.textContent = this._getAgentLabel(aid);
      leftSpan.appendChild(nameSpan);

      if (cycle > 0 && idx >= 4 && idx <= 6) {
        const rw = document.createElement('span');
        rw.className = 'rework-badge';
        rw.textContent = `Rework ${cycle}/2`;
        leftSpan.appendChild(rw);
      }

      const statusSpan = document.createElement('span');
      statusSpan.className = 'step-status';
      statusSpan.textContent = STATUS_LABELS[status] || status;

      li.append(leftSpan, statusSpan);
      li.addEventListener('click', () => this._openAgentModal(aid));
      li.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          this._openAgentModal(aid);
        }
      });
      ul.appendChild(li);
    });
    this._updatePipelineProgress();
  }

  updateStepStatus(stepIdx, status, reworkCycle = 0) {
    const li = document.querySelector(`#stepList .step-item[data-step-index="${stepIdx}"]`);
    if (!li) return;
    li.classList.toggle('active', status === 'running');
    const span = li.querySelector('.step-status');
    if (span) span.textContent = STATUS_LABELS[status] || status;
    this._updatePipelineProgress();

    if (reworkCycle > 0 && stepIdx >= 4 && stepIdx <= 6) {
      let rw = li.querySelector('.rework-badge');
      if (!rw) {
        rw = document.createElement('span');
        rw.className = 'rework-badge';
        li.firstElementChild.appendChild(rw);
      }
      rw.textContent = `Rework ${reworkCycle}/2`;
    }
  }

  renderNeedsYou(inbox) {
    const bar = document.getElementById('needsYouBar');
    const count = document.getElementById('inboxCount');
    if (!inbox) {
      bar.classList.add('hidden');
      count.classList.add('hidden');
      count.textContent = '0';
      return;
    }
    document.getElementById('needsYouTitle').textContent = inbox.title;
    document.getElementById('needsYouReason').textContent = inbox.reason;
    bar.classList.remove('hidden');
    count.classList.remove('hidden');
    count.textContent = '1';
  }

  renderArtifactTabs() {
    const box = document.getElementById('artifactTabs');
    box.replaceChildren();
    for (const [aid, art] of Object.entries(this.artifacts)) {
      const isSelected = this.selectedArtifactKey === aid;
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = `artifact-tab ${isSelected ? 'active' : ''}`;
      btn.setAttribute('aria-pressed', isSelected ? 'true' : 'false');
      btn.textContent = art.file_name;
      btn.addEventListener('click', () => this.selectArtifact(aid, true));
      box.appendChild(btn);
    }
  }

  selectArtifact(aid, userClicked = false) {
    const art = this.artifacts[aid];
    if (!art) return;
    if (userClicked) {
      this._streamingFollow = false;
      const btn = document.getElementById('btnFollowStream');
      if (btn) {
        btn.setAttribute('aria-pressed', 'false');
        btn.classList.remove('active-pill');
      }
    }
    this.selectedArtifactKey = aid;
    document.getElementById('activeArtifactName').textContent = art.file_name;
    document.getElementById('artifactContent').textContent = art.content;
    this.renderArtifactTabs();
  }

  appendChat(sender, color, text) {
    const feed = document.getElementById('chatFeed');
    const div = document.createElement('div');
    div.className = 'chat-msg';
    div.style.borderLeftColor = color || '#38bdf8';
    const strong = document.createElement('strong');
    strong.textContent = `${sender}: `;
    const span = document.createElement('span');
    span.textContent = text;
    div.append(strong, span);
    feed.appendChild(div);
    feed.scrollTop = feed.scrollHeight;
  }

  async _openAgentModal(agentId) {
    try {
      const agents = await apiFetch('/api/agents');
      const item = agents.find((a) => a.profile.agent_id === agentId);
      if (!item) return;

      document.getElementById('agentModalTitle').textContent = `${item.profile.name} — ${item.profile.role}`;
      document.getElementById('cfgAgentId').value = agentId;
      document.getElementById('cfgProvider').value = item.config.provider;
      document.getElementById('cfgModel').value = item.config.model;
      document.getElementById('cfgBaseUrl').value = item.config.base_url || '';
      document.getElementById('cfgApiKey').value = '';
      document.getElementById('cfgKeyStatus').textContent = item.has_api_key
        ? 'Đã có API Key được lưu an toàn.'
        : 'Chưa lưu API Key.';
      document.getElementById('cfgTemp').value = item.config.temperature;
      document.getElementById('cfgMaxTokens').value = item.config.max_tokens;
      document.getElementById('cfgTimeout').value = item.config.timeout_seconds;
      document.getElementById('cfgSystemPrompt').value = item.config.system_prompt || '';
      document.getElementById('cfgOverrideBase').checked = !!item.config.override_base_prompt;
      document.getElementById('cfgTestResult').classList.add('hidden');

      const skillsBox = document.getElementById('cfgSkillsBox');
      skillsBox.replaceChildren();
      const available = this.skillsByAgent[agentId] || [];
      for (const sk of available) {
        const lbl = document.createElement('label');
        lbl.className = 'checkbox-row';
        const cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.value = sk.id;
        cb.checked = (item.config.enabled_skills || []).includes(sk.id);
        const txt = document.createElement('span');
        txt.textContent = sk.name;
        lbl.append(cb, txt);
        skillsBox.appendChild(lbl);
      }

      const mcpsBox = document.getElementById('cfgMcpsBox');
      if (mcpsBox) {
        mcpsBox.replaceChildren();
        const availMcps = this.mcpsByAgent[agentId] || [];
        for (const mcp of availMcps) {
          const lbl = document.createElement('label');
          lbl.className = 'checkbox-row';
          const cb = document.createElement('input');
          cb.type = 'checkbox';
          cb.value = mcp.id;
          cb.checked = (item.config.enabled_mcps || []).includes(mcp.id);
          const txt = document.createElement('span');
          txt.textContent = `${mcp.name} (${mcp.repo})`;
          lbl.append(cb, txt);
          mcpsBox.appendChild(lbl);
        }
      }

      this._currentServiceApis = (item.config.service_apis || []).map((b) => ({ ...b }));
      this._currentServiceHasSecret = { ...(item.service_apis_has_secret || {}) };
      this._pendingServiceSecrets = {};
      this._renderServiceApis();

      document.getElementById('agentConfigDialog').showModal();
    } catch (err) {
      this.appendChat('Error', '#fb7185', `Không mở được cấu hình agent: ${err.message}`);
    }
  }

  _renderServiceApis() {
    const box = document.getElementById('cfgServiceApisList');
    if (!box) return;
    box.replaceChildren();
    if (!this._currentServiceApis.length) {
      const empty = document.createElement('small');
      empty.className = 'muted';
      empty.textContent = 'Chưa gán Service API nào. Bấm "+ Thêm API" để gắn Supabase, Cloudflare hoặc REST API riêng.';
      box.appendChild(empty);
      return;
    }

    this._currentServiceApis.forEach((b, idx) => {
      const card = document.createElement('div');
      card.className = 'svc-card';

      const head = document.createElement('div');
      head.className = 'svc-card-head';
      const title = document.createElement('strong');
      title.textContent = `${b.name} (${b.kind})`;
      const btns = document.createElement('div');
      btns.style.display = 'flex';
      btns.style.gap = '6px';

      const btnTest = document.createElement('button');
      btnTest.type = 'button';
      btnTest.className = 'btn btn-secondary btn-xs';
      btnTest.textContent = 'Test API';
      btnTest.addEventListener('click', async () => {
        const agentId = document.getElementById('cfgAgentId').value;
        try {
          const res = await apiFetch(`/api/agents/${agentId}/test-service`, {
            method: 'POST',
            body: JSON.stringify({
              binding: b,
              api_secret: this._pendingServiceSecrets[b.id] || null,
            }),
          });
          this._showTestResult('cfgTestResult', res.ok, `${b.name}: ${res.message}`);
        } catch (err) {
          this._showTestResult('cfgTestResult', false, err.message);
        }
      });

      const btnDel = document.createElement('button');
      btnDel.type = 'button';
      btnDel.className = 'btn btn-danger btn-xs';
      btnDel.textContent = 'Xóa';
      btnDel.addEventListener('click', () => {
        this._currentServiceApis.splice(idx, 1);
        delete this._pendingServiceSecrets[b.id];
        this._renderServiceApis();
      });

      btns.append(btnTest, btnDel);
      head.append(title, btns);

      const row1 = document.createElement('div');
      row1.className = 'row-2';
      const nameIn = document.createElement('input');
      nameIn.type = 'text';
      nameIn.value = b.name;
      nameIn.setAttribute('aria-label', 'Tên Service API');
      nameIn.placeholder = 'Tên (VD: Supabase)';
      nameIn.addEventListener('input', () => {
        b.name = nameIn.value;
        title.textContent = `${b.name} (${b.kind})`;
      });

      const kindSel = document.createElement('select');
      kindSel.setAttribute('aria-label', 'Loại Service API');
      for (const [val, lbl] of [
        ['supabase', 'Supabase'],
        ['cloudflare', 'Cloudflare'],
        ['custom_rest', 'Custom REST'],
        ['graphql', 'GraphQL'],
      ]) {
        const opt = document.createElement('option');
        opt.value = val;
        opt.textContent = lbl;
        if (b.kind === val) opt.selected = true;
        kindSel.appendChild(opt);
      }
      kindSel.addEventListener('change', () => {
        b.kind = kindSel.value;
        title.textContent = `${b.name} (${b.kind})`;
      });
      row1.append(nameIn, kindSel);

      const urlIn = document.createElement('input');
      urlIn.type = 'url';
      urlIn.value = b.base_url;
      urlIn.setAttribute('aria-label', 'Base URL Service API');
      urlIn.placeholder = 'https://xyz.supabase.co';
      urlIn.addEventListener('input', () => { b.base_url = urlIn.value.trim(); });

      const row2 = document.createElement('div');
      row2.className = 'row-3';
      const hdrIn = document.createElement('input');
      hdrIn.type = 'text';
      hdrIn.value = b.auth_header;
      hdrIn.setAttribute('aria-label', 'Tên Header xác thực');
      hdrIn.placeholder = 'Header (Authorization)';
      hdrIn.addEventListener('input', () => { b.auth_header = hdrIn.value; });

      const envIn = document.createElement('input');
      envIn.type = 'text';
      envIn.value = b.env_var_name;
      envIn.setAttribute('aria-label', 'Tên biến môi trường .env');
      envIn.placeholder = 'Biến .env (SUPABASE_KEY)';
      envIn.addEventListener('input', () => { b.env_var_name = envIn.value; });

      const secIn = document.createElement('input');
      secIn.type = 'password';
      secIn.autocomplete = 'off';
      secIn.setAttribute('aria-label', 'API Key hoặc Token');
      secIn.placeholder = this._currentServiceHasSecret[b.id] ? 'Đã lưu key (nhập để đổi)' : 'API Key / Token';
      secIn.addEventListener('input', () => {
        if (secIn.value.trim()) this._pendingServiceSecrets[b.id] = secIn.value.trim();
        else delete this._pendingServiceSecrets[b.id];
      });
      row2.append(hdrIn, envIn, secIn);

      const notesIn = document.createElement('textarea');
      notesIn.rows = 2;
      notesIn.value = b.spec_notes || '';
      notesIn.setAttribute('aria-label', 'Ghi chú đặc tả API');
      notesIn.placeholder = 'Ghi chú endpoint / schema / quy tắc agent phải tuân theo...';
      notesIn.addEventListener('input', () => { b.spec_notes = notesIn.value; });

      card.append(head, row1, urlIn, row2, notesIn);
      box.appendChild(card);
    });
  }

  _collectAgentPayload() {
    const enabledSkills = Array.from(document.querySelectorAll('#cfgSkillsBox input:checked')).map(
      (el) => el.value
    );
    const enabledMcps = Array.from(document.querySelectorAll('#cfgMcpsBox input:checked')).map(
      (el) => el.value
    );
    const apiKeyVal = document.getElementById('cfgApiKey').value.trim();
    return {
      config: {
        provider: document.getElementById('cfgProvider').value,
        base_url: document.getElementById('cfgBaseUrl').value.trim(),
        model: document.getElementById('cfgModel').value.trim(),
        temperature: Number(document.getElementById('cfgTemp').value),
        max_tokens: Number(document.getElementById('cfgMaxTokens').value),
        timeout_seconds: Number(document.getElementById('cfgTimeout').value),
        system_prompt: document.getElementById('cfgSystemPrompt').value,
        override_base_prompt: document.getElementById('cfgOverrideBase').checked,
        enabled_skills: enabledSkills,
        enabled_mcps: enabledMcps,
        service_apis: this._currentServiceApis || [],
      },
      api_key: apiKeyVal || null,
      service_api_secrets: this._pendingServiceSecrets || null,
    };
  }

  async _saveAgentConfig() {
    const agentId = document.getElementById('cfgAgentId').value;
    const payload = this._collectAgentPayload();
    await apiFetch(`/api/agents/${agentId}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    });
  }

  async _testAgentConn() {
    const agentId = document.getElementById('cfgAgentId').value;
    const btn = document.getElementById('btnTestAgentConn');
    btn.disabled = true;
    try {
      await this._saveAgentConfig();
      const res = await apiFetch(`/api/agents/${agentId}/test`, { method: 'POST' });
      this._showTestResult('cfgTestResult', res.ok, res.message);
    } catch (err) {
      this._showTestResult('cfgTestResult', false, err.message);
    } finally {
      btn.disabled = false;
    }
  }

  async _openNotifModal() {
    try {
      const data = await apiFetch('/api/notifications');
      const cfg = data.config;
      document.getElementById('notifTgEnabled').checked = !!cfg.telegram_enabled;
      document.getElementById('notifTgChatId').value = cfg.telegram_chat_id || '';
      document.getElementById('notifTgToken').value = '';
      document.getElementById('notifVoiceEnabled').checked = !!cfg.enable_voice_call;
      document.getElementById('notifCallUser').value = '';
      document.getElementById('notifCallLang').value = cfg.callmebot_lang || 'vi-VN-Standard-A';
      document.getElementById('notifOnApproval').checked = !!cfg.notify_on_approval_needed;
      document.getElementById('notifTestResult').classList.add('hidden');
      document.getElementById('notificationDialog').showModal();
    } catch (err) {
      this.appendChat('Error', '#fb7185', `Không tải được cài đặt thông báo: ${err.message}`);
    }
  }

  async _saveNotifConfig() {
    const tgToken = document.getElementById('notifTgToken').value.trim();
    const callUser = document.getElementById('notifCallUser').value.trim();
    await apiFetch('/api/notifications', {
      method: 'PUT',
      body: JSON.stringify({
        config: {
          telegram_enabled: document.getElementById('notifTgEnabled').checked,
          telegram_chat_id: document.getElementById('notifTgChatId').value.trim(),
          enable_voice_call: document.getElementById('notifVoiceEnabled').checked,
          callmebot_lang: document.getElementById('notifCallLang').value.trim() || 'vi-VN-Standard-A',
          notify_on_approval_needed: document.getElementById('notifOnApproval').checked,
        },
        telegram_bot_token: tgToken || null,
        callmebot_user: callUser || null,
      }),
    });
  }

  async _testNotif() {
    const btn = document.getElementById('btnTestNotif');
    btn.disabled = true;
    try {
      await this._saveNotifConfig();
      const res = await apiFetch('/api/notifications/test', { method: 'POST' });
      const lines = [];
      let allOk = true;
      if (res.telegram) {
        allOk = allOk && !!res.telegram.ok;
        lines.push(`Telegram: ${res.telegram.message}`);
      }
      if (res.voice_call) {
        allOk = allOk && !!res.voice_call.ok;
        lines.push(`Voice Call: ${res.voice_call.message}`);
      }
      if (res.info) {
        allOk = true;
        lines.push(res.info);
      }
      this._showTestResult('notifTestResult', allOk, lines.join(' | '));
    } catch (err) {
      this._showTestResult('notifTestResult', false, err.message);
    } finally {
      btn.disabled = false;
    }
  }

  _showTestResult(elId, ok, text) {
    const el = document.getElementById(elId);
    el.textContent = text;
    el.style.borderColor = ok ? 'var(--ok)' : 'var(--danger)';
    el.classList.remove('hidden');
  }
}
