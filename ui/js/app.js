/**
 * Main ES Module entrypoint orchestrating ws_client.js, canvas_25d.js, and ui_panels.js.
 */

import { OfficeCanvas25D } from './canvas_25d.js';
import { OfficeUiPanels } from './ui_panels.js';
import { OfficeWsClient } from './ws_client.js';

const canvasEl = document.getElementById('officeCanvas');
const canvas25d = new OfficeCanvas25D(canvasEl);

let panels = null;

const wsClient = new OfficeWsClient(
  (event) => {
    if (panels) panels.handleEvent(event);
  },
  (status) => {
    const badge = document.getElementById('wsStatusBadge');
    const retryBtn = document.getElementById('btnRetryWs');
    if (!badge) return;
    if (status === 'connected') {
      badge.textContent = 'Trực tuyến';
      badge.className = 'badge badge-ok';
      if (retryBtn) retryBtn.classList.add('hidden');
    } else if (status === 'connecting') {
      badge.textContent = 'Đang kết nối...';
      badge.className = 'badge badge-warn';
      if (retryBtn) retryBtn.classList.add('hidden');
    } else {
      badge.textContent = 'Mất kết nối';
      badge.className = 'badge badge-danger';
      if (retryBtn) retryBtn.classList.remove('hidden');
    }
  }
);

panels = new OfficeUiPanels(wsClient, canvas25d);
panels.initData();
wsClient.connect();
